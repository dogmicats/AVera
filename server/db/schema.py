"""Versioned SQLite schemas for catalog.db and user.db.

Key invariants:
  - Physical separation: catalog.db (directory/scrape/sources) vs user.db (user memory/AI/auth).
  - canonical_key is the cross-source stable business key across both DBs.
  - All core user-state tables in user.db reserve `user_id INTEGER NOT NULL DEFAULT 1`.
"""

from __future__ import annotations

PENDING_KEY_MIGRATIONS = """
CREATE TABLE IF NOT EXISTS pending_key_migrations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    old_key TEXT NOT NULL,
    new_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(old_key, new_key)
);
"""

TASK_LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS task_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'scrape',
    action TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',
    summary TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    item_id INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_task_logs_created ON task_logs(created_at DESC, id DESC);
"""

CATALOG_SCHEMA_V1 = PENDING_KEY_MIGRATIONS + TASK_LOG_SCHEMA + """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS libraries (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    library_key       TEXT NOT NULL UNIQUE,
    name              TEXT NOT NULL,
    provider          TEXT NOT NULL,  -- local | strm | emby | jellyfin | legacy_amane
    root_path         TEXT NOT NULL DEFAULT '',
    read_only         INTEGER NOT NULL DEFAULT 1,
    writeback_enabled INTEGER NOT NULL DEFAULT 0,
    config_json       TEXT NOT NULL DEFAULT '{}',
    last_scan_at      TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS catalog_items (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key      TEXT NOT NULL UNIQUE,
    number             TEXT NOT NULL DEFAULT '',
    title              TEXT NOT NULL DEFAULT '',
    original_title     TEXT NOT NULL DEFAULT '',
    plot               TEXT NOT NULL DEFAULT '',
    actors_json        TEXT NOT NULL DEFAULT '[]',
    tags_json          TEXT NOT NULL DEFAULT '[]',
    studio             TEXT NOT NULL DEFAULT '',
    series             TEXT NOT NULL DEFAULT '',
    publisher          TEXT NOT NULL DEFAULT '',
    director           TEXT NOT NULL DEFAULT '',
    release_date       TEXT NOT NULL DEFAULT '',
    runtime_sec        INTEGER NOT NULL DEFAULT 0,
    content_type       TEXT NOT NULL DEFAULT '',
    poster_path        TEXT NOT NULL DEFAULT '',
    fanart_path        TEXT NOT NULL DEFAULT '',
    extrafanart_json   TEXT NOT NULL DEFAULT '[]',
    scores_json        TEXT NOT NULL DEFAULT '{}',
    trailer_urls_json  TEXT NOT NULL DEFAULT '[]',
    locked_fields_json TEXT NOT NULL DEFAULT '[]',
    is_non_standard    INTEGER NOT NULL DEFAULT 0,
    legacy_metadata_id INTEGER,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_catalog_items_number ON catalog_items(number);
CREATE INDEX IF NOT EXISTS idx_catalog_items_release ON catalog_items(release_date DESC);
CREATE INDEX IF NOT EXISTS idx_catalog_items_legacy_id ON catalog_items(legacy_metadata_id);

CREATE TABLE IF NOT EXISTS catalog_sources (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id          INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    provider         TEXT NOT NULL,
    external_id      TEXT NOT NULL DEFAULT '',
    library_key      TEXT NOT NULL DEFAULT '',
    file_path        TEXT NOT NULL DEFAULT '',
    stream_ref       TEXT NOT NULL DEFAULT '',
    is_online        INTEGER NOT NULL DEFAULT 1,
    is_strm          INTEGER NOT NULL DEFAULT 0,
    disc_part        TEXT NOT NULL DEFAULT '',
    file_size        INTEGER NOT NULL DEFAULT 0,
    duration_sec     INTEGER NOT NULL DEFAULT 0,
    version_tags_json TEXT NOT NULL DEFAULT '[]',
    media_info_json  TEXT NOT NULL DEFAULT '{}',
    has_external_sub INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    UNIQUE(provider, library_key, file_path, external_id)
);

CREATE INDEX IF NOT EXISTS idx_catalog_sources_item ON catalog_sources(item_id);
CREATE INDEX IF NOT EXISTS idx_catalog_sources_lib ON catalog_sources(library_key);

CREATE TABLE IF NOT EXISTS item_completeness (
    item_id       INTEGER PRIMARY KEY REFERENCES catalog_items(id) ON DELETE CASCADE,
    tier0_status  TEXT NOT NULL DEFAULT 'ok',
    tier1_json    TEXT NOT NULL DEFAULT '{}',
    tier2_json    TEXT NOT NULL DEFAULT '{}',
    next_retry_at TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scrape_raw_cache (
    source_id     TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    fetched_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(source_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS translation_cache (
    src_hash        TEXT NOT NULL,
    target_lang     TEXT NOT NULL DEFAULT 'zh-CN',
    field_type      TEXT NOT NULL,
    prompt_ver      TEXT NOT NULL DEFAULT 'v1',
    translated_text TEXT NOT NULL,
    provider        TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    PRIMARY KEY(src_hash, target_lang, field_type, prompt_ver)
);

CREATE TABLE IF NOT EXISTS actors (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name TEXT NOT NULL UNIQUE,
    aliases_json   TEXT NOT NULL DEFAULT '[]',
    birthday       TEXT NOT NULL DEFAULT '',
    gender         TEXT NOT NULL DEFAULT 'female',
    avatar_path    TEXT NOT NULL DEFAULT '',
    bio_json       TEXT NOT NULL DEFAULT '{}',
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS item_actors (
    item_id  INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    actor_id INTEGER NOT NULL REFERENCES actors(id) ON DELETE CASCADE,
    PRIMARY KEY(item_id, actor_id)
);

CREATE TABLE IF NOT EXISTS catalog_comments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT 'scraped',
    body          TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_catalog_comments_ck ON catalog_comments(canonical_key);

CREATE TABLE IF NOT EXISTS path_mappings (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    name               TEXT NOT NULL UNIQUE,
    source_prefix      TEXT NOT NULL,
    target_prefix      TEXT NOT NULL,
    desktop_smb_prefix TEXT NOT NULL DEFAULT '',
    priority           INTEGER NOT NULL DEFAULT 100,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS catalog_fts USING fts5(
    canonical_key,
    number,
    title,
    plot,
    actors_text,
    tags_text,
    studio,
    series,
    tokenize='unicode61'
);
"""

USER_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT ''
);

-- Auth & device sessions (Zero ?token= query auth)
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    role          TEXT NOT NULL DEFAULT 'admin', -- admin | viewer
    password_hash TEXT NOT NULL,
    salt          TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS device_sessions (
    session_id   TEXT PRIMARY KEY,
    user_id      INTEGER NOT NULL DEFAULT 1 REFERENCES users(id) ON DELETE CASCADE,
    role         TEXT NOT NULL DEFAULT 'admin',
    device_name  TEXT NOT NULL DEFAULT 'Web Browser',
    device_type  TEXT NOT NULL DEFAULT 'web', -- web | desktop | harmony | android | ios | cli
    csrf_token   TEXT NOT NULL,
    ip           TEXT NOT NULL DEFAULT '',
    user_agent   TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    revoked_at   TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS scoped_tokens (
    token_id     TEXT PRIMARY KEY,
    user_id      INTEGER NOT NULL DEFAULT 1,
    name         TEXT NOT NULL,
    scope        TEXT NOT NULL, -- userscript | mcp:read | mcp:curate | mcp:admin | api
    token_hash   TEXT NOT NULL UNIQUE,
    created_at   TEXT NOT NULL,
    last_used_at TEXT NOT NULL DEFAULT '',
    revoked_at   TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS cast_tokens (
    token         TEXT PRIMARY KEY,
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS login_attempts (
    ip            TEXT PRIMARY KEY,
    fail_count    INTEGER NOT NULL DEFAULT 0,
    locked_until  REAL NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL
);

-- 1. Core Watch Memory (canonical_key anchored + user_id DEFAULT 1)
CREATE TABLE IF NOT EXISTS favorites (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS history (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    position      REAL NOT NULL DEFAULT 0,
    duration      REAL NOT NULL DEFAULT 0,
    played_at     TEXT NOT NULL,
    client_ts     REAL NOT NULL DEFAULT 0,
    finished      INTEGER NOT NULL DEFAULT 0,
    plays         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS play_progress (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    at            TEXT NOT NULL,
    local_date    TEXT NOT NULL,
    local_hour    INTEGER NOT NULL DEFAULT -1,
    position      REAL NOT NULL DEFAULT 0,
    duration      REAL NOT NULL DEFAULT 0,
    src           TEXT NOT NULL DEFAULT 'app',
    trusted       INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_play_progress_ck ON play_progress(user_id, canonical_key, at);

CREATE TABLE IF NOT EXISTS watch_later (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS user_ratings (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    score         INTEGER NOT NULL,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS user_comments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    body          TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS annotations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    file_key      TEXT NOT NULL DEFAULT '',
    t_ms          INTEGER NOT NULL,
    body          TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collections (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL DEFAULT 1,
    name       TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'static', -- static | smart | moment
    rule_json  TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE(user_id, name)
);

CREATE TABLE IF NOT EXISTS collection_items (
    user_id       INTEGER NOT NULL DEFAULT 1,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    start_ms      INTEGER NOT NULL DEFAULT 0,
    end_ms        INTEGER NOT NULL DEFAULT 0,
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    PRIMARY KEY(collection_id, canonical_key, start_ms)
);

CREATE TABLE IF NOT EXISTS stream_choice (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    file_key      TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS search_history (
    user_id    INTEGER NOT NULL DEFAULT 1,
    norm       TEXT NOT NULL,
    q          TEXT NOT NULL,
    hits       INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    used_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, norm)
);

CREATE TABLE IF NOT EXISTS search_alias (
    user_id    INTEGER NOT NULL DEFAULT 1,
    alias      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    target     TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(user_id, alias, kind, target)
);

CREATE TABLE IF NOT EXISTS search_miss (
    user_id  INTEGER NOT NULL DEFAULT 1,
    q        TEXT NOT NULL,
    raw      TEXT NOT NULL,
    hits     INTEGER NOT NULL DEFAULT 0,
    times    INTEGER NOT NULL DEFAULT 1,
    first_at TEXT NOT NULL,
    last_at  TEXT NOT NULL,
    PRIMARY KEY(user_id, q)
);

CREATE TABLE IF NOT EXISTS name_variant (
    user_id INTEGER NOT NULL DEFAULT 1,
    alias   TEXT NOT NULL,
    kind    TEXT NOT NULL,
    target  TEXT NOT NULL,
    PRIMARY KEY(user_id, alias, kind, target)
);

-- 2. Stats & Taste History
CREATE TABLE IF NOT EXISTS stats_daily (
    user_id       INTEGER NOT NULL DEFAULT 1,
    date          TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    scope         TEXT NOT NULL DEFAULT 'real',
    secs          REAL NOT NULL DEFAULT 0,
    samples       INTEGER NOT NULL DEFAULT 0,
    max_pos       REAL NOT NULL DEFAULT 0,
    duration      REAL NOT NULL DEFAULT 0,
    finished      INTEGER NOT NULL DEFAULT 0,
    version       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user_id, date, canonical_key, scope)
);

CREATE TABLE IF NOT EXISTS stats_hour (
    user_id    INTEGER NOT NULL DEFAULT 1,
    local_date TEXT NOT NULL,
    local_hour INTEGER NOT NULL,
    scope      TEXT NOT NULL DEFAULT 'real',
    secs       REAL NOT NULL DEFAULT 0,
    samples    INTEGER NOT NULL DEFAULT 0,
    version    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user_id, local_date, local_hour, scope)
);

CREATE TABLE IF NOT EXISTS stats_heat (
    user_id       INTEGER NOT NULL DEFAULT 1,
    local_date    TEXT NOT NULL,
    canonical_key TEXT NOT NULL, -- 'ALL' for global total
    bucket        INTEGER NOT NULL,
    scope         TEXT NOT NULL DEFAULT 'real',
    secs          REAL NOT NULL DEFAULT 0,
    version       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user_id, local_date, canonical_key, bucket, scope)
);

CREATE TABLE IF NOT EXISTS stats_meta (
    user_id INTEGER NOT NULL DEFAULT 1,
    key     TEXT NOT NULL,
    value   TEXT NOT NULL,
    PRIMARY KEY(user_id, key)
);

CREATE TABLE IF NOT EXISTS tier_snapshot (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL DEFAULT 1,
    filters    TEXT NOT NULL,
    payload    TEXT NOT NULL,
    summary    TEXT NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    thumbs     TEXT NOT NULL,
    created_at TEXT NOT NULL,
    picked     INTEGER NOT NULL DEFAULT 0
);

-- 3. Manual Overrides & Preferences
CREATE TABLE IF NOT EXISTS meta_override (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    fields_json   TEXT NOT NULL DEFAULT '{}',
    cover         TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS cover_override (
    user_id    INTEGER NOT NULL DEFAULT 1,
    kind       TEXT NOT NULL,
    key        TEXT NOT NULL,
    url        TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(user_id, kind, key)
);

CREATE TABLE IF NOT EXISTS temp_cover (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    file_id       INTEGER NOT NULL DEFAULT 0,
    ms            INTEGER NOT NULL DEFAULT 0,
    ready         INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS facet_hidden (
    user_id    INTEGER NOT NULL DEFAULT 1,
    kind       TEXT NOT NULL,
    facet_key  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(user_id, kind, facet_key)
);

CREATE TABLE IF NOT EXISTS facet_rating (
    user_id    INTEGER NOT NULL DEFAULT 1,
    kind       TEXT NOT NULL,
    facet_key  TEXT NOT NULL,
    stars      INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id, kind, facet_key)
);

CREATE TABLE IF NOT EXISTS actor_favorites (
    user_id    INTEGER NOT NULL DEFAULT 1,
    actor_key  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(user_id, actor_key)
);

CREATE TABLE IF NOT EXISTS actor_gallery (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL DEFAULT 1,
    actor_key  TEXT NOT NULL,
    url        TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, actor_key, url)
);

CREATE TABLE IF NOT EXISTS still_likes (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    url           TEXT NOT NULL,
    ratio         REAL NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key, url)
);

CREATE TABLE IF NOT EXISTS frame_picks (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    file_id       INTEGER NOT NULL DEFAULT 0,
    ms            INTEGER NOT NULL,
    strong        INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key, file_id, ms)
);

CREATE TABLE IF NOT EXISTS highlight_scores (
    canonical_key TEXT PRIMARY KEY,
    scores_json   TEXT NOT NULL DEFAULT '{}',
    updated_at    TEXT NOT NULL
);

-- 4. Subtitle Assets & Choice Memory
CREATE TABLE IF NOT EXISTS subtitle_choice (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    subtitle_id   TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS subtitle_item (
    subtitle_id   TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY(subtitle_id, canonical_key)
);

CREATE TABLE IF NOT EXISTS subtitle_owned (
    canonical_key TEXT NOT NULL,
    filename      TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT '',
    provider      TEXT NOT NULL DEFAULT '',
    analysis_only INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    PRIMARY KEY(canonical_key, filename)
);

CREATE TABLE IF NOT EXISTS subtitle_version (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key TEXT NOT NULL,
    filename      TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT '',
    provider      TEXT NOT NULL DEFAULT '',
    sid           TEXT NOT NULL DEFAULT '',
    action        TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);

-- 5. AI Experience Assets (lossless migration & M3 runtime ready)
CREATE TABLE IF NOT EXISTS media_palettes (
    canonical_key TEXT PRIMARY KEY,
    dominant      TEXT NOT NULL,
    secondary     TEXT NOT NULL,
    muted_bg      TEXT NOT NULL,
    glow          TEXT NOT NULL,
    on_dominant   TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_chapters (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key   TEXT NOT NULL,
    subtitle_sha256 TEXT NOT NULL DEFAULT '',
    prompt_ver      TEXT NOT NULL DEFAULT 'v1',
    summary         TEXT NOT NULL DEFAULT '',
    chapters_json   TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'ok',
    updated_at      TEXT NOT NULL,
    UNIQUE(canonical_key, subtitle_sha256, prompt_ver)
);

CREATE TABLE IF NOT EXISTS plot_tags (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    status     TEXT NOT NULL DEFAULT 'seed', -- seed | promoted | candidate
    hit_count  INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plot_tag_aliases (
    alias      TEXT PRIMARY KEY,
    target     TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_plot_tags (
    canonical_key TEXT NOT NULL,
    tag_name      TEXT NOT NULL,
    confidence    REAL NOT NULL DEFAULT 1.0,
    created_at    TEXT NOT NULL,
    PRIMARY KEY(canonical_key, tag_name)
);

CREATE TABLE IF NOT EXISTS story_scripts (
    canonical_key TEXT NOT NULL,
    style         TEXT NOT NULL DEFAULT 'default',
    pages_json    TEXT NOT NULL DEFAULT '[]',
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(canonical_key, style)
);

CREATE TABLE IF NOT EXISTS llm_usage_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_type  TEXT NOT NULL,
    model      TEXT NOT NULL DEFAULT '',
    tok_in     INTEGER NOT NULL DEFAULT 0,
    tok_out    INTEGER NOT NULL DEFAULT 0,
    cost       REAL NOT NULL DEFAULT 0.0,
    status     TEXT NOT NULL DEFAULT 'ok',
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS still_embeddings (
    canonical_key TEXT NOT NULL,
    still_ref     TEXT NOT NULL,
    model         TEXT NOT NULL DEFAULT '',
    vector_blob   BLOB,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(canonical_key, still_ref)
);

CREATE TABLE IF NOT EXISTS still_attrs (
    canonical_key TEXT NOT NULL,
    still_ref     TEXT NOT NULL,
    attrs_json    TEXT NOT NULL DEFAULT '{}',
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(canonical_key, still_ref)
);

CREATE TABLE IF NOT EXISTS visual_channels (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL DEFAULT 1,
    slug        TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    prompt_text TEXT NOT NULL DEFAULT '',
    is_preset   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS actor_photos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_key  TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'sns', -- sns | gravure | official
    file_path  TEXT NOT NULL,
    attrs_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE(actor_key, file_path)
);

CREATE TABLE IF NOT EXISTS radar_follows (
    user_id    INTEGER NOT NULL DEFAULT 1,
    actor_key  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(user_id, actor_key)
);

CREATE TABLE IF NOT EXISTS actor_source_ids (
    actor_key  TEXT NOT NULL,
    source     TEXT NOT NULL,
    source_id  TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(actor_key, source)
);

CREATE TABLE IF NOT EXISTS radar_items (
    canonical_key TEXT NOT NULL,
    actor_key     TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT '',
    meta_json     TEXT NOT NULL DEFAULT '{}',
    state         TEXT NOT NULL DEFAULT 'new',
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(canonical_key, actor_key)
);

-- 6. Subscription Pool & Tombstone Ledger (physically isolated from catalog_items)
CREATE TABLE IF NOT EXISTS subscription_pool_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    channel       TEXT NOT NULL DEFAULT 'manual', -- radar | userscript | rss | upgrade | manual | legacy_pending
    decision      TEXT NOT NULL DEFAULT 'pending', -- pending | wanted | upgrade_queued | fulfilled | skipped
    ingest_note   TEXT NOT NULL DEFAULT '',
    meta_json     TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE(user_id, canonical_key, channel)
);

CREATE TABLE IF NOT EXISTS tombstone_ledger (
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT 'skipped',
    source        TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key)
);

-- 7. Legacy private extension staging hook (ok_films, ingest_queue, facet_merge_*)
CREATE TABLE IF NOT EXISTS legacy_ext_records (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ext_name      TEXT NOT NULL,
    table_name    TEXT NOT NULL,
    record_key    TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    migrated_at   TEXT NOT NULL,
    UNIQUE(ext_name, table_name, record_key)
);

-- 8. Settings & Backup Ledger
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    is_secret  INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS backup_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    filename   TEXT NOT NULL,
    kind       TEXT NOT NULL, -- scheduled | manual | pre_upgrade | pre_import
    size_bytes INTEGER NOT NULL DEFAULT 0,
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""

CATALOG_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS learned_affix_rules (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern         TEXT NOT NULL UNIQUE,
    kind            TEXT NOT NULL DEFAULT 'prefix', -- prefix | suffix
    sample_filename TEXT NOT NULL DEFAULT '',
    hit_count       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scrape_triage_inbox (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path              TEXT NOT NULL UNIQUE,
    library_key            TEXT NOT NULL DEFAULT '',
    extracted_number       TEXT NOT NULL DEFAULT '',
    status                 TEXT NOT NULL DEFAULT 'red', -- green | yellow | red | resolved | non_standard
    reason_code            TEXT NOT NULL DEFAULT '',
    reason_human           TEXT NOT NULL DEFAULT '',
    impact_scope           TEXT NOT NULL DEFAULT '',
    suggested_fixes_json   TEXT NOT NULL DEFAULT '[]',
    diagnostics_json       TEXT NOT NULL DEFAULT '{}',
    candidates_json        TEXT NOT NULL DEFAULT '[]',
    resolved_canonical_key TEXT NOT NULL DEFAULT '',
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_triage_status ON scrape_triage_inbox(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS scraper_source_health (
    source_id            TEXT PRIMARY KEY,
    state                TEXT NOT NULL DEFAULT 'healthy', -- healthy | degraded | tripped
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error           TEXT NOT NULL DEFAULT '',
    cooldown_until       REAL NOT NULL DEFAULT 0,
    last_ok_at           TEXT NOT NULL DEFAULT '',
    updated_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rule_pack_versions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    pack_name    TEXT NOT NULL DEFAULT 'default',
    version      TEXT NOT NULL,
    sha256       TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    active       INTEGER NOT NULL DEFAULT 1,
    applied_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recycle_bin_records (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key     TEXT NOT NULL,
    original_path     TEXT NOT NULL,
    recycled_path     TEXT NOT NULL,
    file_size         INTEGER NOT NULL DEFAULT 0,
    version_tags_json TEXT NOT NULL DEFAULT '[]',
    reason            TEXT NOT NULL DEFAULT 'quality_upgrade',
    deleted_at        TEXT NOT NULL,
    restored_at       TEXT NOT NULL DEFAULT ''
);
"""

USER_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS caretaker_jobs (
    job_id               TEXT PRIMARY KEY,
    name                 TEXT NOT NULL,
    category             TEXT NOT NULL DEFAULT 'builtin', -- builtin | external
    description          TEXT NOT NULL DEFAULT '',
    enabled              INTEGER NOT NULL DEFAULT 1,
    schedule_mode        TEXT NOT NULL DEFAULT 'night_only', -- immediate | night_only | manual
    sla_minutes          INTEGER NOT NULL DEFAULT 1440,
    state                TEXT NOT NULL DEFAULT 'healthy', -- healthy | degraded | needs_attention | stalled
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_run_at          TEXT NOT NULL DEFAULT '',
    last_ok_at           TEXT NOT NULL DEFAULT '',
    last_summary         TEXT NOT NULL DEFAULT '',
    last_error           TEXT NOT NULL DEFAULT '',
    fix_hint             TEXT NOT NULL DEFAULT '',
    stats_json           TEXT NOT NULL DEFAULT '{}',
    webhook_notified_at  TEXT NOT NULL DEFAULT '',
    updated_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS caretaker_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id       TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'ok', -- ok | partial | failed
    summary      TEXT NOT NULL DEFAULT '',
    affected_n   INTEGER NOT NULL DEFAULT 0,
    details_json TEXT NOT NULL DEFAULT '[]',
    started_at   TEXT NOT NULL,
    finished_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_caretaker_runs_job ON caretaker_runs(job_id, finished_at DESC);

CREATE TABLE IF NOT EXISTS caretaker_incidents (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id            TEXT NOT NULL,
    severity          TEXT NOT NULL DEFAULT 'needs_attention', -- degraded | needs_attention | stalled
    title             TEXT NOT NULL,
    reason_human      TEXT NOT NULL DEFAULT '',
    impact_scope      TEXT NOT NULL DEFAULT '',
    actionable_fixes  TEXT NOT NULL DEFAULT '[]',
    diagnostics_json  TEXT NOT NULL DEFAULT '{}',
    status            TEXT NOT NULL DEFAULT 'open', -- open | resolved
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_caretaker_incidents_status ON caretaker_incidents(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS smart_collections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL DEFAULT 1,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    rules_json  TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS moment_playlists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL DEFAULT 1,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS moment_playlist_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id   INTEGER NOT NULL REFERENCES moment_playlists(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    label         TEXT NOT NULL DEFAULT '',
    start_ms      INTEGER NOT NULL DEFAULT 0,
    end_ms        INTEGER NOT NULL DEFAULT 0,
    quote_text    TEXT NOT NULL DEFAULT '',
    sort_order    INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sniff_resources (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key TEXT NOT NULL,
    protocol      TEXT NOT NULL DEFAULT 'magnet', -- magnet | ed2k
    title         TEXT NOT NULL DEFAULT '',
    uri           TEXT NOT NULL,
    file_size     INTEGER NOT NULL DEFAULT 0,
    badges_json   TEXT NOT NULL DEFAULT '[]',
    quality_score INTEGER NOT NULL DEFAULT 0,
    source_plugin TEXT NOT NULL DEFAULT 'builtin',
    published_at  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    UNIQUE(canonical_key, uri)
);

CREATE INDEX IF NOT EXISTS idx_sniff_ck ON sniff_resources(canonical_key, quality_score DESC);

CREATE TABLE IF NOT EXISTS plugin_registry (
    plugin_id     TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    version       TEXT NOT NULL DEFAULT '0.1.0',
    slot          TEXT NOT NULL, -- sources | scrapers | enrichers | actions | automations | themes_widgets
    enabled       INTEGER NOT NULL DEFAULT 1,
    source_type   TEXT NOT NULL DEFAULT 'local', -- local | builtin_example | repo
    source_path   TEXT NOT NULL DEFAULT '',
    manifest_json TEXT NOT NULL DEFAULT '{}',
    config_json   TEXT NOT NULL DEFAULT '{}',
    status        TEXT NOT NULL DEFAULT 'loaded', -- loaded | disabled | error
    last_error    TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shorts_feedback (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    heat_level    INTEGER NOT NULL DEFAULT 2,
    action        TEXT NOT NULL, -- skip_fast | complete | like | jump_full
    watch_ms      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS organize_policies (
    library_key        TEXT PRIMARY KEY,
    enabled            INTEGER NOT NULL DEFAULT 0, -- Master safety switch: strictly OFF by default
    preset             TEXT NOT NULL DEFAULT 'flat_number', -- flat_number | actor_hierarchy | custom
    template           TEXT NOT NULL DEFAULT '{number}/{number}{version_suffix}{disc_part}',
    mode               TEXT NOT NULL DEFAULT 'move', -- move | hardlink | copy | symlink
    conflict_policy    TEXT NOT NULL DEFAULT 'skip', -- skip | dedupe_suffix | quality_compare
    write_nfo          INTEGER NOT NULL DEFAULT 0,
    write_images       INTEGER NOT NULL DEFAULT 0,
    auto_on_tier0      INTEGER NOT NULL DEFAULT 0,
    cleanup_empty_dirs INTEGER NOT NULL DEFAULT 1,
    target_root        TEXT NOT NULL DEFAULT '',
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS organize_ledger (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id           TEXT NOT NULL,
    library_key        TEXT NOT NULL,
    canonical_key      TEXT NOT NULL,
    source_id          INTEGER NOT NULL DEFAULT 0,
    src_path           TEXT NOT NULL,
    dst_path           TEXT NOT NULL,
    sidecars_json      TEXT NOT NULL DEFAULT '[]', -- [{src, dst}]
    created_files_json TEXT NOT NULL DEFAULT '[]', -- [path] (e.g. generated .nfo / poster.jpg)
    mode               TEXT NOT NULL DEFAULT 'move',
    status             TEXT NOT NULL DEFAULT 'applied', -- applied | rolled_back | failed
    error              TEXT NOT NULL DEFAULT '',
    executed_at        TEXT NOT NULL,
    rolled_back_at     TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_organize_ledger_batch ON organize_ledger(batch_id, id DESC);
"""

USER_SCHEMA_V3 = """
ALTER TABLE meta_override ADD COLUMN wide TEXT NOT NULL DEFAULT '';
ALTER TABLE cover_override ADD COLUMN wide TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS self_facets (
    user_id    INTEGER NOT NULL DEFAULT 1,
    kind       TEXT NOT NULL, -- series | tag
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(user_id, kind, name)
);

CREATE TABLE IF NOT EXISTS banner_ok (
    canonical_key TEXT PRIMARY KEY,
    url           TEXT NOT NULL DEFAULT '',
    ratio         REAL NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS img_dims (
    url        TEXT PRIMARY KEY,
    w          INTEGER NOT NULL DEFAULT 0,
    h          INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS name_pinyin (
    kind     TEXT NOT NULL,
    name     TEXT NOT NULL,
    initials TEXT NOT NULL DEFAULT '',
    pinyin   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(kind, name)
);

CREATE TABLE IF NOT EXISTS subtitle_queue (
    canonical_key   TEXT PRIMARY KEY,
    state           TEXT NOT NULL DEFAULT 'queued', -- queued | matched | confirmed | failed | skipped
    lang            TEXT NOT NULL DEFAULT 'chs',
    candidates_json TEXT NOT NULL DEFAULT '[]',
    chosen_json     TEXT NOT NULL DEFAULT '{}',
    source          TEXT NOT NULL DEFAULT '',
    version         TEXT NOT NULL DEFAULT '',
    note            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subtitle_auto_tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    state        TEXT NOT NULL DEFAULT 'queued', -- queued | running | done | cancelled | failed
    scope        TEXT NOT NULL DEFAULT '',
    total        INTEGER NOT NULL DEFAULT 0,
    done         INTEGER NOT NULL DEFAULT 0,
    ok_count     INTEGER NOT NULL DEFAULT 0,
    results_json TEXT NOT NULL DEFAULT '[]',
    note         TEXT NOT NULL DEFAULT '',
    error        TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    finished_at  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS qr_login_sessions (
    code             TEXT PRIMARY KEY,
    state            TEXT NOT NULL DEFAULT 'pending', -- pending | approved | consumed | expired
    device_name      TEXT NOT NULL DEFAULT 'Mobile App',
    approved_user_id INTEGER NOT NULL DEFAULT 0,
    bearer_token     TEXT NOT NULL DEFAULT '',
    csrf_token       TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    expires_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id    INTEGER PRIMARY KEY,
    prefs_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
"""

USER_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS ingest_pipeline_jobs (
    canonical_key      TEXT PRIMARY KEY,
    library_key        TEXT NOT NULL DEFAULT '',
    file_path          TEXT NOT NULL DEFAULT '',
    has_nfo            INTEGER NOT NULL DEFAULT 0,
    is_non_standard    INTEGER NOT NULL DEFAULT 0,
    stage              INTEGER NOT NULL DEFAULT 0, -- 0=queued, 1=stage1_done, 2=stage2_done, 3=stage3_done, 4=done
    state              TEXT NOT NULL DEFAULT 'pending', -- pending | running | deferred_night | done | failed
    stage_results_json TEXT NOT NULL DEFAULT '{}',
    attempts           INTEGER NOT NULL DEFAULT 0,
    last_error         TEXT NOT NULL DEFAULT '',
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    finished_at        TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_ingest_pipeline_state ON ingest_pipeline_jobs(state, updated_at ASC);

CREATE TABLE IF NOT EXISTS ingest_flywheel_daily (
    date               TEXT PRIMARY KEY,
    new_ingested       INTEGER NOT NULL DEFAULT 0,
    auto_scraped       INTEGER NOT NULL DEFAULT 0,
    auto_subtitled     INTEGER NOT NULL DEFAULT 0,
    auto_chapters      INTEGER NOT NULL DEFAULT 0,
    auto_translated    INTEGER NOT NULL DEFAULT 0,
    auto_organized     INTEGER NOT NULL DEFAULT 0,
    pool_fulfilled     INTEGER NOT NULL DEFAULT 0,
    upgrade_candidates INTEGER NOT NULL DEFAULT 0,
    triage_routed      INTEGER NOT NULL DEFAULT 0,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS library_dir_mtimes (
    library_key TEXT NOT NULL,
    dir_path    TEXT NOT NULL,
    mtime_ns    INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY(library_key, dir_path)
);
"""

USER_SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS pool_channels (
    channel                TEXT PRIMARY KEY,
    name                   TEXT NOT NULL DEFAULT '',
    enabled                INTEGER NOT NULL DEFAULT 1,
    dispatch_mode          TEXT NOT NULL DEFAULT 'manual_review', -- manual_review | auto_push
    poll_interval_minutes  INTEGER NOT NULL DEFAULT 360,
    auto_push_filters_json TEXT NOT NULL DEFAULT '{}',
    updated_at             TEXT NOT NULL
);
"""

# Safe idempotent ALTER TABLE columns ensured before USER_SCHEMA_V6 indexes run
USER_SCHEMA_V6_COLUMNS: list[tuple[str, str, str]] = [
    ("users", "display_name", "TEXT NOT NULL DEFAULT ''"),
    ("users", "avatar_url", "TEXT NOT NULL DEFAULT ''"),
    ("users", "is_disabled", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "hidden_on_login", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "allowed_library_ids_json", "TEXT"),
    ("users", "can_download", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "can_use_ai", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "ai_daily_budget_usd", "REAL"),
    ("users", "can_cast", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "can_edit_meta", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "max_concurrent_sessions", "INTEGER NOT NULL DEFAULT 0"),
    ("llm_usage_log", "user_id", "INTEGER NOT NULL DEFAULT 1"),
]

USER_SCHEMA_V6 = """
UPDATE users SET can_edit_meta = 1 WHERE role = 'admin';
CREATE INDEX IF NOT EXISTS idx_users_active_role ON users(role, is_disabled);
CREATE INDEX IF NOT EXISTS idx_llm_usage_user_date ON llm_usage_log(user_id, created_at);
"""

# Safe idempotent ALTER TABLE columns ensured before CATALOG_SCHEMA_V3 indexes run
CATALOG_SCHEMA_V3_COLUMNS: list[tuple[str, str, str]] = [
    ("catalog_items", "media_orientation", "TEXT NOT NULL DEFAULT ''"),
    ("catalog_items", "episode_group_key", "TEXT NOT NULL DEFAULT ''"),
    ("catalog_items", "episode_no", "TEXT NOT NULL DEFAULT ''"),
    ("catalog_items", "classification_confidence", "TEXT NOT NULL DEFAULT 'high'"),
    ("catalog_items", "classification_reason", "TEXT NOT NULL DEFAULT ''"),
    ("catalog_items", "has_metadata", "INTEGER NOT NULL DEFAULT 1"),
    ("catalog_sources", "oshash", "TEXT NOT NULL DEFAULT ''"),
    ("catalog_sources", "rel_path", "TEXT NOT NULL DEFAULT ''"),
    ("catalog_sources", "video_width", "INTEGER NOT NULL DEFAULT 0"),
    ("catalog_sources", "video_height", "INTEGER NOT NULL DEFAULT 0"),
]

CATALOG_SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS smart_groups (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    group_key          TEXT NOT NULL UNIQUE,
    name               TEXT NOT NULL,
    icon               TEXT NOT NULL DEFAULT '📁',
    filter_json        TEXT NOT NULL DEFAULT '{}',
    include_keys_json  TEXT NOT NULL DEFAULT '[]',
    exclude_keys_json  TEXT NOT NULL DEFAULT '[]',
    pinned             INTEGER NOT NULL DEFAULT 1,
    visibility_mode    TEXT NOT NULL DEFAULT 'normal',   -- normal | hide_home | private
    view_mode          TEXT NOT NULL DEFAULT 'auto',     -- auto | poster_2x3 | landscape_16x9 | shorts_9x16
    default_sort       TEXT NOT NULL DEFAULT 'release',
    sort_order         INTEGER NOT NULL DEFAULT 100,
    owner_user_id      INTEGER NOT NULL DEFAULT 0,
    is_system_preset   INTEGER NOT NULL DEFAULT 0,
    item_count         INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id           INTEGER NOT NULL REFERENCES smart_groups(id) ON DELETE CASCADE,
    item_id            INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    membership_source  TEXT NOT NULL DEFAULT 'rule',     -- rule | pinned
    PRIMARY KEY (group_id, item_id)
);

CREATE INDEX IF NOT EXISTS idx_group_members_item ON group_members(item_id);
CREATE INDEX IF NOT EXISTS idx_catalog_sources_oshash ON catalog_sources(oshash);
CREATE INDEX IF NOT EXISTS idx_catalog_items_ctype ON catalog_items(content_type);
CREATE INDEX IF NOT EXISTS idx_catalog_items_epgroup ON catalog_items(episode_group_key);
"""

CATALOG_SCHEMA_V4_COLUMNS: list[tuple[str, str, str]] = [
    ("actors", "creator_kind", "TEXT NOT NULL DEFAULT 'jav_actor'"),
    ("actors", "social_handle", "TEXT NOT NULL DEFAULT ''"),
    ("actors", "platform", "TEXT NOT NULL DEFAULT ''"),
    ("actors", "auto_match_enabled", "INTEGER NOT NULL DEFAULT 1"),
]

CATALOG_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS video_fingerprints (
    source_id           INTEGER PRIMARY KEY REFERENCES catalog_sources(id) ON DELETE CASCADE,
    item_id             INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    library_key         TEXT NOT NULL DEFAULT '',
    oshash              TEXT NOT NULL DEFAULT '',
    duration_sec        INTEGER NOT NULL DEFAULT 0,
    width               INTEGER NOT NULL DEFAULT 0,
    height              INTEGER NOT NULL DEFAULT 0,
    fps                 REAL NOT NULL DEFAULT 0,
    bitrate_kbps        INTEGER NOT NULL DEFAULT 0,
    codec               TEXT NOT NULL DEFAULT '',
    vhash_hex           TEXT NOT NULL DEFAULT '',
    keyframe_seq_json   TEXT NOT NULL DEFAULT '[]',
    preview_frames_json TEXT NOT NULL DEFAULT '[]',
    watermark_penalty   INTEGER NOT NULL DEFAULT 0,
    computed_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS duplicate_candidates (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source_a_id         INTEGER NOT NULL REFERENCES catalog_sources(id) ON DELETE CASCADE,
    source_b_id         INTEGER NOT NULL REFERENCES catalog_sources(id) ON DELETE CASCADE,
    item_a_id           INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    item_b_id           INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    match_kind          TEXT NOT NULL DEFAULT 'exact_reencode', -- exact_reencode | intro_shifted | subclip_in_compilation
    confidence          REAL NOT NULL DEFAULT 0.0,
    hamming_avg         REAL NOT NULL DEFAULT 64.0,
    offset_sec          REAL NOT NULL DEFAULT 0.0,
    recommended_keep    TEXT NOT NULL DEFAULT 'a',              -- a | b
    status              TEXT NOT NULL DEFAULT 'open',           -- open | merged | dismissed
    detail_json         TEXT NOT NULL DEFAULT '{}',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    UNIQUE(source_a_id, source_b_id)
);

CREATE INDEX IF NOT EXISTS idx_video_fp_item ON video_fingerprints(item_id);
CREATE INDEX IF NOT EXISTS idx_video_fp_dur ON video_fingerprints(duration_sec);
CREATE INDEX IF NOT EXISTS idx_dup_cand_status ON duplicate_candidates(status, confidence DESC);
CREATE INDEX IF NOT EXISTS idx_actors_creator_kind ON actors(creator_kind);
"""

CATALOG_SCHEMA_V5_COLUMNS: list[tuple[str, str, str]] = [
    ("actors", "locked_fields_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("actors", "profile_source", "TEXT NOT NULL DEFAULT 'manual'"),
    ("actors", "external_ids_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("actors", "tags_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("actors", "confidence", "TEXT NOT NULL DEFAULT 'high'"),
    ("catalog_items", "external_ids_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("catalog_items", "series_title", "TEXT NOT NULL DEFAULT ''"),
    ("catalog_items", "episode_sort_num", "REAL NOT NULL DEFAULT 0.0"),
]

CATALOG_SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS creator_packs (
    pack_id        TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    source_url     TEXT NOT NULL DEFAULT '',
    pack_format    TEXT NOT NULL DEFAULT 'avera_v1',   -- avera_v1 | stash_json | gfriends | csv
    etag           TEXT NOT NULL DEFAULT '',
    entry_count    INTEGER NOT NULL DEFAULT 0,
    enabled        INTEGER NOT NULL DEFAULT 1,
    last_synced_at TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS creator_blocklist (
    token_norm TEXT PRIMARY KEY,
    reason     TEXT NOT NULL DEFAULT 'user_dismissed',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_catalog_items_series_title ON catalog_items(series_title);
CREATE INDEX IF NOT EXISTS idx_catalog_items_ep_sort ON catalog_items(episode_group_key, episode_sort_num);
CREATE INDEX IF NOT EXISTS idx_actors_profile_source ON actors(profile_source);
"""

CATALOG_SCHEMA_V6 = """
-- Public media linkage only. Task ownership and activity are stored in user.db.
CREATE TABLE IF NOT EXISTS local_copy_proofs (
    local_source_id INTEGER PRIMARY KEY REFERENCES catalog_sources(id) ON DELETE CASCADE,
    origin_source_id INTEGER NOT NULL,
    origin_revision TEXT NOT NULL,
    same_cut INTEGER NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    sha256 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_copy_origin ON local_copy_proofs(origin_source_id);
"""

CATALOG_SCHEMA_V8 = """
-- Keep a removed current ID from resolving to somebody else's legacy metadata ID.
-- Deliberately contains no title, URL, account information or copy of the record.
CREATE TABLE IF NOT EXISTS retired_catalog_ids (id INTEGER PRIMARY KEY);
CREATE INDEX IF NOT EXISTS idx_scrape_raw_cache_key ON scrape_raw_cache(canonical_key);
"""

CATALOG_SCHEMA_V10 = """
-- A library sweep can touch updated_at without changing any visible data.
-- Leave unrecorded history unknown. A renamed file retains its identity.
CREATE TABLE IF NOT EXISTS catalog_metadata_changes (
    item_id INTEGER PRIMARY KEY REFERENCES catalog_items(id) ON DELETE CASCADE,
    changed_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS catalog_metadata_changed AFTER UPDATE ON catalog_items
WHEN OLD.title IS NOT NEW.title OR OLD.original_title IS NOT NEW.original_title
 OR OLD.plot IS NOT NEW.plot OR OLD.actors_json IS NOT NEW.actors_json OR OLD.tags_json IS NOT NEW.tags_json
 OR OLD.studio IS NOT NEW.studio OR OLD.series IS NOT NEW.series OR OLD.publisher IS NOT NEW.publisher
 OR OLD.director IS NOT NEW.director OR OLD.release_date IS NOT NEW.release_date
 OR OLD.runtime_sec IS NOT NEW.runtime_sec OR OLD.poster_path IS NOT NEW.poster_path
 OR OLD.fanart_path IS NOT NEW.fanart_path OR OLD.extrafanart_json IS NOT NEW.extrafanart_json
BEGIN
    INSERT INTO catalog_metadata_changes(item_id,changed_at) VALUES(NEW.id, strftime('%Y-%m-%dT%H:%M:%SZ','now'))
    ON CONFLICT(item_id) DO UPDATE SET changed_at=excluded.changed_at;
END;
CREATE TABLE IF NOT EXISTS source_observations (
    source_id INTEGER PRIMARY KEY REFERENCES catalog_sources(id) ON DELETE CASCADE,
    duration_sec INTEGER NOT NULL DEFAULT 0,
    width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0,
    codec TEXT NOT NULL DEFAULT '', measured_at TEXT NOT NULL DEFAULT '',
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    replaced_at TEXT NOT NULL DEFAULT '',
    missing_at TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS catalog_source_replaced AFTER UPDATE OF file_size,oshash ON catalog_sources
WHEN (OLD.file_size>0 AND NEW.file_size>0 AND OLD.file_size!=NEW.file_size)
 OR (OLD.oshash!='' AND NEW.oshash!='' AND OLD.oshash!=NEW.oshash)
BEGIN
    INSERT OR REPLACE INTO source_observations(source_id,replaced_at)
    VALUES(NEW.id,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
END;
CREATE TRIGGER IF NOT EXISTS catalog_source_recovered AFTER UPDATE OF is_online ON catalog_sources
WHEN NEW.is_online=1 AND OLD.is_online=0
BEGIN
    UPDATE source_observations SET missing_at='' WHERE source_id=NEW.id AND missing_at!='';
END;
"""


CATALOG_SCHEMA_V11 = """
-- Stable filesystem evidence is collected only during ordinary local scans.
-- Different or unavailable volumes never supply proof of an individual loss.
CREATE TABLE IF NOT EXISTS source_locations (
    source_id INTEGER PRIMARY KEY REFERENCES catalog_sources(id) ON DELETE CASCADE,
    root_identity TEXT NOT NULL,
    folder_identity TEXT NOT NULL,
    file_identity TEXT NOT NULL
);
"""


CATALOG_SCHEMA_V12 = """
-- One monotonic change per existing work, regardless of the number of scans,
-- versions or accounts. No user preferences or links in the shared catalog.
CREATE TABLE IF NOT EXISTS inventory_changes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL UNIQUE REFERENCES catalog_items(id) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS inventory_source_new AFTER INSERT ON catalog_sources
BEGIN
    INSERT INTO inventory_changes(item_id) VALUES(NEW.item_id)
    ON CONFLICT(item_id) DO UPDATE SET seq=excluded.seq;
END;
CREATE TRIGGER IF NOT EXISTS inventory_source_changed
AFTER UPDATE OF item_id,library_key,provider,file_path,file_size,is_online,is_strm,
    stream_ref,external_id,version_tags_json,has_external_sub,created_at ON catalog_sources
WHEN NEW.item_id IS NOT OLD.item_id OR NEW.library_key IS NOT OLD.library_key
    OR NEW.provider IS NOT OLD.provider OR NEW.file_path IS NOT OLD.file_path
    OR NEW.file_size IS NOT OLD.file_size OR NEW.is_online IS NOT OLD.is_online
    OR NEW.is_strm IS NOT OLD.is_strm OR NEW.stream_ref IS NOT OLD.stream_ref
    OR NEW.external_id IS NOT OLD.external_id OR NEW.version_tags_json IS NOT OLD.version_tags_json
    OR NEW.has_external_sub IS NOT OLD.has_external_sub OR NEW.created_at IS NOT OLD.created_at
BEGIN
    INSERT INTO inventory_changes(item_id)
    SELECT id FROM catalog_items WHERE id IN (NEW.item_id, OLD.item_id)
    ON CONFLICT(item_id) DO UPDATE SET seq=excluded.seq;
END;
CREATE TRIGGER IF NOT EXISTS inventory_source_removed AFTER DELETE ON catalog_sources
BEGIN
    INSERT INTO inventory_changes(item_id)
    SELECT id FROM catalog_items WHERE id=OLD.item_id
    ON CONFLICT(item_id) DO UPDATE SET seq=excluded.seq;
END;
CREATE TRIGGER IF NOT EXISTS inventory_work_changed AFTER UPDATE OF canonical_key,number ON catalog_items
WHEN NEW.canonical_key IS NOT OLD.canonical_key OR NEW.number IS NOT OLD.number
BEGIN
    INSERT INTO inventory_changes(item_id) VALUES(NEW.id)
    ON CONFLICT(item_id) DO UPDATE SET seq=excluded.seq;
END;
"""

# An outer UPSERT can override INSERT OR REPLACE in a trigger. Explicitly
# invalidate only the replaced file's measurements, including on a second swap.
# The migration runner commits the version record in this transaction.
CATALOG_SCHEMA_V13 = """
BEGIN IMMEDIATE;
DROP TRIGGER IF EXISTS catalog_source_replaced;
CREATE TRIGGER catalog_source_replaced AFTER UPDATE OF file_size,oshash ON catalog_sources
WHEN (OLD.file_size>0 AND NEW.file_size>0 AND OLD.file_size!=NEW.file_size)
 OR (OLD.oshash!='' AND NEW.oshash!='' AND OLD.oshash!=NEW.oshash)
BEGIN
    DELETE FROM source_observations WHERE source_id=NEW.id;
    INSERT INTO source_observations(source_id,replaced_at)
    VALUES(NEW.id,strftime('%Y-%m-%dT%H:%M:%SZ','now'));
END;
"""


# SQL only marks changed identities. Older tools can still write without
# registering a Python function. Existing rows are indexed, never merged on upgrade.
CATALOG_SCHEMA_V14 = """
BEGIN IMMEDIATE;
CREATE TABLE actor_name_keys (
    actor_id INTEGER NOT NULL REFERENCES actors(id) ON DELETE CASCADE,
    name_key TEXT NOT NULL,
    PRIMARY KEY (actor_id,name_key)
);
CREATE INDEX idx_actor_name_lookup ON actor_name_keys(name_key,actor_id);
CREATE TABLE actor_credit_evidence (
    item_id INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    actor_id INTEGER NOT NULL REFERENCES actors(id) ON DELETE CASCADE,
    owner_key TEXT NOT NULL,
    alternate_key TEXT NOT NULL,
    PRIMARY KEY(item_id,actor_id)
);
CREATE INDEX idx_actor_credit_alias ON actor_credit_evidence(alternate_key,actor_id);
CREATE TRIGGER actor_credit_expired AFTER DELETE ON item_actors BEGIN
    DELETE FROM actor_credit_evidence WHERE actor_id=OLD.actor_id AND item_id=OLD.item_id;
END;
CREATE TABLE actor_name_changes (
    actor_id INTEGER PRIMARY KEY REFERENCES actors(id) ON DELETE CASCADE,
    old_aliases TEXT NOT NULL, dirty INTEGER NOT NULL DEFAULT 1,
    check_added INTEGER NOT NULL DEFAULT 0
);
INSERT INTO actor_name_changes(actor_id,old_aliases) SELECT id,aliases_json FROM actors;
CREATE TRIGGER actor_name_created AFTER INSERT ON actors BEGIN
    INSERT INTO actor_name_changes(actor_id,old_aliases,check_added)
    VALUES(NEW.id,'[]',NEW.aliases_json!='[]');
END;
CREATE TRIGGER actor_name_changed AFTER UPDATE OF canonical_name,aliases_json ON actors
WHEN OLD.canonical_name IS NOT NEW.canonical_name OR OLD.aliases_json IS NOT NEW.aliases_json
BEGIN
    INSERT INTO actor_name_changes(actor_id,old_aliases,check_added)
    VALUES(NEW.id,OLD.aliases_json,OLD.aliases_json IS NOT NEW.aliases_json)
    ON CONFLICT(actor_id) DO UPDATE SET dirty=1,check_added=max(check_added,excluded.check_added);
END;
CREATE TABLE actor_identity_review (
    actor_id INTEGER NOT NULL REFERENCES actors(id) ON DELETE CASCADE,
    candidate_id INTEGER NOT NULL REFERENCES actors(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    PRIMARY KEY(actor_id,candidate_id)
);
CREATE TABLE actor_identity_merges (
    old_id INTEGER PRIMARY KEY,
    keep_id INTEGER NOT NULL,
    reason TEXT NOT NULL,
    old_profile TEXT NOT NULL,
    prior_profile TEXT NOT NULL,
    credits TEXT NOT NULL,
    after_digest TEXT NOT NULL,
    merged_at TEXT NOT NULL
);
"""

CATALOG_SCHEMA_V15 = """
CREATE TABLE creator_claim_batches (
 id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL, created_at TEXT NOT NULL,
 actor_id INTEGER NOT NULL, label TEXT NOT NULL, entries TEXT NOT NULL,
 rule_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE creator_exact_rules (
 package TEXT PRIMARY KEY, rule_id TEXT NOT NULL UNIQUE,
 actor_id INTEGER NOT NULL REFERENCES actors(id) ON DELETE CASCADE,
 label TEXT NOT NULL, created_at TEXT NOT NULL
);
"""

CATALOG_SCHEMA_V16 = """
-- An explicit library decision, not a recycle job. Never move or open a file.
CREATE TABLE removed_review_sources (
    source_id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
    library_key TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    oshash TEXT NOT NULL,
    mount_stamp_ns INTEGER NOT NULL,
    snapshot TEXT NOT NULL CHECK(json_valid(snapshot)),
    revision TEXT NOT NULL,
    UNIQUE(library_key, file_path)
);
CREATE INDEX removed_review_item ON removed_review_sources(item_id);
"""

CATALOG_MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "M1 initial dual-DB catalog schema with canonical_key & FTS5", CATALOG_SCHEMA_V1),
    (2, "M2 scraper triage inbox, learned affixes, source circuit breaker, rule packs, recycle bin", CATALOG_SCHEMA_V2),
    (3, "Unified Media Chassis V2: oshash fingerprints, 7-type classifier, multi-episode groups & materialized smart_groups", CATALOG_SCHEMA_V3),
    (4, "Creator Hub & Local Perceptual Video Dedup (vHash, keyframe sliding-window & duplicate_candidates)", CATALOG_SCHEMA_V4),
    (5, "Zero-Touch Creator Metadata Engine: actor locks/sources, external_ids, AI comic-drama episode_sort_num, creator_packs & blocklist", CATALOG_SCHEMA_V5),
    (6, "Verified independent copies and edition evidence", CATALOG_SCHEMA_V6),
    # Data-only migration. Run the same Python predicate used by interactive filtering.
    (7, "Apply saved release years to existing rule-based group members", ""),
    (8, "Retired catalog IDs and indexed metadata provenance", CATALOG_SCHEMA_V8),
    (9, "Recover missing LTX marks from registered source names", ""),
    (10, "Per-file measurements and independent catalog activity dates", CATALOG_SCHEMA_V10),
    (11, "Local source identity for conservative missing-file review", CATALOG_SCHEMA_V11),
    (12, "Coalesced inventory changes for account-local checks", CATALOG_SCHEMA_V12),
    (13, "Invalidate measurements on repeated replacements at one path", CATALOG_SCHEMA_V13),
    (14, "Indexed performer names and targeted alias reconciliation", CATALOG_SCHEMA_V14),
    (15, "Reversible creator credits and exact directory rules", CATALOG_SCHEMA_V15),
    (16, "Reversible source exclusions from file review", CATALOG_SCHEMA_V16),
]

USER_SCHEMA_V7 = """
CREATE TABLE IF NOT EXISTS radar_subscriptions (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id              INTEGER NOT NULL DEFAULT 1,
    kind                 TEXT NOT NULL DEFAULT 'actor',      -- actor | keyword | studio | director | series
    target_value         TEXT NOT NULL,
    mode                 TEXT NOT NULL DEFAULT 'new_only',   -- new_only | full_backfill
    noise_preset_enabled INTEGER NOT NULL DEFAULT 1,
    exclude_keywords_json TEXT NOT NULL DEFAULT '[]',
    aliases_json         TEXT NOT NULL DEFAULT '[]',
    baseline_date        TEXT NOT NULL DEFAULT '',
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    UNIQUE(user_id, kind, target_value)
);

CREATE TABLE IF NOT EXISTS ai_stage_snapshots (
    stage_id      TEXT PRIMARY KEY,
    user_id       INTEGER NOT NULL DEFAULT 1,
    view_type     TEXT NOT NULL,
    title         TEXT NOT NULL DEFAULT '',
    payload_json  TEXT NOT NULL DEFAULT '{}',
    deep_link     TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_radar_subs_user ON radar_subscriptions(user_id, kind);
CREATE INDEX IF NOT EXISTS idx_ai_stage_user_exp ON ai_stage_snapshots(user_id, expires_at);
"""

USER_SCHEMA_V8 = """
CREATE TABLE IF NOT EXISTS actor_sns_links (
    actor_id INTEGER NOT NULL, platform TEXT NOT NULL, url TEXT NOT NULL,
    handle TEXT NOT NULL DEFAULT '', verified INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL, PRIMARY KEY(actor_id, platform)
);
-- Keep name-based legacy imports intact while new providers use stable actor IDs.
ALTER TABLE actor_source_ids RENAME TO actor_source_ids_v1;
CREATE TABLE actor_source_ids (
    actor_id INTEGER, provider TEXT, ext_id TEXT, updated_at TEXT NOT NULL,
    actor_key TEXT, source TEXT, source_id TEXT,
    PRIMARY KEY(actor_id, provider), UNIQUE(actor_key, source)
);
INSERT INTO actor_source_ids(actor_key, source, source_id, updated_at)
SELECT actor_key, source, source_id, updated_at FROM actor_source_ids_v1;
DROP TABLE actor_source_ids_v1;
CREATE TABLE IF NOT EXISTS radar_provider_health (
    provider TEXT PRIMARY KEY, fail_count INTEGER DEFAULT 0, cooldown_until REAL DEFAULT 0,
    last_error TEXT DEFAULT '', updated_at TEXT DEFAULT ''
);
ALTER TABLE radar_follows ADD COLUMN last_sync TEXT NOT NULL DEFAULT '';
ALTER TABLE radar_follows ADD COLUMN last_status TEXT NOT NULL DEFAULT 'never';
ALTER TABLE radar_follows ADD COLUMN last_error TEXT NOT NULL DEFAULT '';
ALTER TABLE radar_follows ADD COLUMN last_fetched INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS cloud_dir_index (
    library_key TEXT NOT NULL, rel_path TEXT NOT NULL,
    depth INTEGER NOT NULL DEFAULT 0, mtime_ns INTEGER NOT NULL DEFAULT 0,
    last_checked_ts REAL NOT NULL DEFAULT 0, last_changed_ts REAL NOT NULL DEFAULT 0,
    is_hot INTEGER NOT NULL DEFAULT 0, pinned_hot INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(library_key, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_cloud_rotation ON cloud_dir_index(library_key, last_checked_ts);
"""

USER_SCHEMA_V9 = """
CREATE TABLE IF NOT EXISTS creator_discover_entries (
    canonical_key TEXT PRIMARY KEY,
    canonical_name TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'cn_selfie',
    platform TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT '口碑精选',
    aliases_json TEXT NOT NULL DEFAULT '[]',
    handles_json TEXT NOT NULL DEFAULT '[]',
    style_tags_json TEXT NOT NULL DEFAULT '[]',
    bio TEXT NOT NULL DEFAULT '',
    signature_works_json TEXT NOT NULL DEFAULT '[]',
    recent_highlights_json TEXT NOT NULL DEFAULT '[]',
    search_keywords_json TEXT NOT NULL DEFAULT '[]',
    source_kind TEXT NOT NULL DEFAULT 'curated',
    source_plugin TEXT NOT NULL DEFAULT '',
    source_name TEXT NOT NULL DEFAULT '站内精选',
    source_url TEXT NOT NULL DEFAULT '',
    trend_score REAL NOT NULL DEFAULT 50.0,
    trend_badge TEXT NOT NULL DEFAULT '',
    avatar_url TEXT NOT NULL DEFAULT '',
    preview_images_json TEXT NOT NULL DEFAULT '[]',
    visuals_updated_at TEXT NOT NULL DEFAULT '',
    dismissed INTEGER NOT NULL DEFAULT 0,
    first_seen_at TEXT NOT NULL DEFAULT '',
    last_seen_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_creator_discover_active
    ON creator_discover_entries(dismissed, source_kind, trend_score DESC);
"""

USER_SCHEMA_V10_COLUMNS = [
    ("annotations", "needs_version_match", "INTEGER NOT NULL DEFAULT 0"),
    ("annotations", "source_uid", "TEXT NOT NULL DEFAULT ''"),
    ("annotations", "legacy_file_key", "TEXT NOT NULL DEFAULT ''"),
]

USER_SCHEMA_V10 = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_annotations_source_uid
    ON annotations(user_id, source_uid) WHERE source_uid != '';
CREATE INDEX IF NOT EXISTS idx_annotations_user_ck_file
    ON annotations(user_id, canonical_key, file_key, t_ms);
"""

# Pre-v11 results had no owner. A single-user installation has an unambiguous
# owner. On a shared installation retain those rows under a reserved owner;
# do not infer the author of an ignore or a private follow from a name.
USER_SCHEMA_V11 = """
BEGIN IMMEDIATE;
ALTER TABLE radar_items RENAME TO radar_items_unscoped;
CREATE TABLE radar_items (
    user_id        INTEGER NOT NULL DEFAULT 1,
    kind           TEXT NOT NULL DEFAULT 'actor',
    canonical_key  TEXT NOT NULL,
    actor_key      TEXT NOT NULL,
    source         TEXT NOT NULL DEFAULT '',
    meta_json      TEXT NOT NULL DEFAULT '{}',
    state          TEXT NOT NULL DEFAULT 'new',
    updated_at     TEXT NOT NULL,
    PRIMARY KEY(user_id, canonical_key, kind, actor_key)
);
INSERT INTO radar_items(user_id,canonical_key,actor_key,source,meta_json,state,updated_at)
SELECT (SELECT CASE WHEN count(*)>1 THEN 0 ELSE coalesce(min(id),1) END FROM users),
       canonical_key,actor_key,source,meta_json,state,updated_at FROM radar_items_unscoped;
DROP TABLE radar_items_unscoped;
CREATE INDEX idx_radar_user_target ON radar_items(user_id,kind,actor_key,updated_at DESC);
CREATE TABLE radar_checks (
    user_id        INTEGER NOT NULL,
    kind           TEXT NOT NULL,
    target_value   TEXT NOT NULL,
    last_attempt   TEXT NOT NULL,
    last_sync      TEXT NOT NULL DEFAULT '',
    last_status    TEXT NOT NULL DEFAULT 'never',
    last_error     TEXT NOT NULL DEFAULT '',
    last_fetched   INTEGER NOT NULL DEFAULT 0,
    last_added     INTEGER NOT NULL DEFAULT 0,
    last_sources   TEXT NOT NULL DEFAULT '',
    resume_json    TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(user_id,kind,target_value)
);
INSERT INTO radar_checks(user_id,kind,target_value,last_attempt,last_sync,last_status,last_error,last_fetched)
  SELECT user_id,'actor',actor_key,last_sync,last_sync,last_status,last_error,last_fetched FROM radar_follows;
-- Older installations also stored a global list. Never attribute a shared
-- account's follows to other people. Existing per-user rows always win.
INSERT OR IGNORE INTO subscription_pool_items
    (user_id, canonical_key, channel, decision, meta_json, created_at, updated_at)
SELECT u.id, 'creator:' || CAST(j.value AS INTEGER), 'creator_selfie', 'following',
       json_object('creator_id',CAST(j.value AS INTEGER)), a.updated_at, a.updated_at
FROM app_settings a JOIN users u ON u.role='admin'
JOIN json_each(CASE WHEN json_valid(a.value_json) THEN a.value_json ELSE '[]' END) j
WHERE a.key IN ('creator_subscriptions','creator_sniff_subscriptions')
  AND (SELECT count(*) FROM users)=1 AND a.is_secret=0
  AND CAST(j.value AS INTEGER)>0 AND CAST(CAST(j.value AS INTEGER) AS TEXT)=CAST(j.value AS TEXT);
"""

USER_SCHEMA_V12 = """
BEGIN IMMEDIATE;
ALTER TABLE history ADD COLUMN file_key TEXT NOT NULL DEFAULT '';
ALTER TABLE history ADD COLUMN source_stamp TEXT NOT NULL DEFAULT '';
ALTER TABLE moment_playlist_items ADD COLUMN file_key TEXT NOT NULL DEFAULT '';
ALTER TABLE moment_playlist_items ADD COLUMN source_stamp TEXT NOT NULL DEFAULT '';
CREATE TABLE history_versions (
    user_id       INTEGER NOT NULL,
    canonical_key TEXT NOT NULL,
    file_key      TEXT NOT NULL,
    source_stamp  TEXT NOT NULL DEFAULT '',
    position      REAL NOT NULL,
    duration      REAL NOT NULL,
    played_at     TEXT NOT NULL,
    client_ts     REAL NOT NULL DEFAULT 0,
    finished      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user_id, canonical_key, file_key),
    FOREIGN KEY(user_id,canonical_key) REFERENCES history(user_id,canonical_key)
        ON DELETE CASCADE ON UPDATE CASCADE
);
"""

USER_SCHEMA_V13 = """
-- A task is an explicit action. Never replay legacy_ext_records, including on upgrade.
CREATE TABLE IF NOT EXISTS local_copy_jobs (
    job_id TEXT PRIMARY KEY,
    identity TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    source_id INTEGER NOT NULL,
    target_key TEXT NOT NULL,
    choice TEXT NOT NULL,
    label TEXT NOT NULL,
    title TEXT NOT NULL,
    target_name TEXT NOT NULL,
    state TEXT NOT NULL,
    failure TEXT NOT NULL DEFAULT '',
    bytes_done INTEGER NOT NULL DEFAULT 0,
    bytes_total INTEGER NOT NULL DEFAULT 0,
    local_source_id INTEGER,
    generation INTEGER NOT NULL DEFAULT 1,
    manifest_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_local_copies_owner ON local_copy_jobs(user_id, item_id, updated_at);
"""

USER_SCHEMA_V14 = """
-- Per-person clues. Keep pre-upgrade rows and the original ids in the single-user account.
-- The separately stored private pool payload remains attached to its actual owner.
CREATE TABLE IF NOT EXISTS sniff_scoped (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    protocol TEXT NOT NULL DEFAULT 'magnet',
    title TEXT NOT NULL DEFAULT '',
    uri TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    badges_json TEXT NOT NULL DEFAULT '[]',
    quality_score INTEGER NOT NULL DEFAULT 0,
    source_plugin TEXT NOT NULL DEFAULT 'builtin',
    published_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(user_id,canonical_key,uri)
);
INSERT OR IGNORE INTO sniff_scoped(id,user_id,canonical_key,protocol,title,uri,file_size,badges_json,
                                   quality_score,source_plugin,published_at,created_at)
SELECT id,1,canonical_key,protocol,title,uri,file_size,badges_json,quality_score,source_plugin,published_at,created_at
FROM sniff_resources s
WHERE NOT EXISTS(SELECT 1 FROM subscription_pool_items p WHERE p.canonical_key=s.canonical_key
 AND json_valid(p.meta_json) AND EXISTS (SELECT 1 FROM json_each(p.meta_json,'$.links') WHERE value=s.uri));
INSERT OR IGNORE INTO sniff_scoped(user_id,canonical_key,protocol,title,uri,file_size,badges_json,
                                    quality_score,source_plugin,published_at,created_at)
SELECT p.user_id,s.canonical_key,s.protocol,s.title,s.uri,s.file_size,s.badges_json,s.quality_score,
       s.source_plugin,s.published_at,s.created_at
FROM subscription_pool_items p JOIN sniff_resources s ON s.canonical_key=p.canonical_key
WHERE json_valid(p.meta_json)
AND EXISTS (SELECT 1 FROM json_each(p.meta_json,'$.links') WHERE value=s.uri);
CREATE INDEX IF NOT EXISTS idx_sniff_scoped_rank ON sniff_scoped(user_id,canonical_key,quality_score DESC);
CREATE TABLE IF NOT EXISTS pool_deliveries (
    user_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id,item_id),
    FOREIGN KEY(item_id) REFERENCES subscription_pool_items(id) ON DELETE CASCADE
);
"""

USER_SCHEMA_V15 = """
-- One current change per account and work. A newer delivery has a new id so
-- acknowledging an older page cannot also clear the newly arrived version.
CREATE TABLE IF NOT EXISTS personal_updates (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    canonical_key TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK(kind IN ('follow','ready')),
    pool_item_id  INTEGER,
    source_id     INTEGER,
    feature       TEXT NOT NULL DEFAULT '',
    observed_at   TEXT NOT NULL,
    seen_at       TEXT,
    UNIQUE(user_id, canonical_key)
);
CREATE INDEX IF NOT EXISTS idx_personal_unread ON personal_updates(user_id,id DESC) WHERE seen_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_personal_day ON personal_updates(user_id,observed_at);
"""

USER_SCHEMA_V16 = """
-- The migration runner commits the version marker with this transaction.
BEGIN IMMEDIATE;
-- Existing records keep their recorded edition key. Never derive provenance
-- from whatever happens to occupy the same path on upgrade.
ALTER TABLE frame_picks ADD COLUMN source_stamp TEXT NOT NULL DEFAULT '';
ALTER TABLE frame_picks ADD COLUMN file_revision TEXT NOT NULL DEFAULT '';
ALTER TABLE frame_picks ADD COLUMN legacy_file_id INTEGER NOT NULL DEFAULT 0;
ALTER TABLE annotations ADD COLUMN source_stamp TEXT NOT NULL DEFAULT '';
ALTER TABLE user_comments ADD COLUMN client_id TEXT NOT NULL DEFAULT '';
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_memory_retry ON user_comments(user_id,canonical_key,client_id)
    WHERE client_id != '';
CREATE INDEX IF NOT EXISTS idx_user_memory_comments ON user_comments(user_id,canonical_key,updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_memory_marks ON annotations(user_id,canonical_key,created_at DESC);
-- A clip starting at the opening frame is not a whole-work membership.
-- Both must be able to coexist and be removed independently.
CREATE TABLE collection_items_v16 (
    user_id       INTEGER NOT NULL DEFAULT 1,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    start_ms      INTEGER NOT NULL DEFAULT 0,
    end_ms        INTEGER NOT NULL DEFAULT 0,
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    PRIMARY KEY(collection_id, canonical_key, start_ms, end_ms)
);
INSERT INTO collection_items_v16(user_id,collection_id,canonical_key,start_ms,end_ms,note,created_at)
    SELECT user_id,collection_id,canonical_key,start_ms,end_ms,note,created_at FROM collection_items;
DROP TABLE collection_items;
ALTER TABLE collection_items_v16 RENAME TO collection_items;
CREATE INDEX IF NOT EXISTS idx_user_memory_lists ON collection_items(user_id,canonical_key);
"""


USER_SCHEMA_V17 = """
-- User-defined labels never enter the shared catalog, its search index or scraping output.
-- Keep an explicit removal so a second Amane import cannot resurrect the user's old label.
CREATE TABLE IF NOT EXISTS personal_tags (
    user_id       INTEGER NOT NULL,
    canonical_key TEXT NOT NULL,
    name          TEXT NOT NULL,
    origin        TEXT NOT NULL DEFAULT 'manual',
    removed       INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY(user_id,canonical_key,name)
);
CREATE INDEX IF NOT EXISTS idx_personal_tags_by_name ON personal_tags(user_id,name,canonical_key)
    WHERE removed=0;
"""


USER_SCHEMA_V18 = """
-- Each source is a size-capped snapshot, replaced in place on an explicitly requested refresh.
CREATE TABLE IF NOT EXISTS short_drama_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_key TEXT NOT NULL,
    name TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('paste','feed','index')),
    url TEXT NOT NULL DEFAULT '',
    items_json TEXT NOT NULL DEFAULT '[]',
    warning TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    UNIQUE(user_id,source_key)
);
CREATE TABLE IF NOT EXISTS short_drama_follows (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    series_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(user_id,series_key)
);
"""


USER_SCHEMA_V19 = """
-- Only fixed public directory snapshots are shared. Selections and episode observations are private.
CREATE TABLE IF NOT EXISTS drama_boards (
    source TEXT PRIMARY KEY,
    items_json TEXT NOT NULL DEFAULT '[]',
    older_json TEXT NOT NULL DEFAULT '[]',
    next_page INTEGER NOT NULL DEFAULT 0,
    older_warning TEXT NOT NULL DEFAULT '',
    older_retry_at INTEGER NOT NULL DEFAULT 0,
    checked_at INTEGER NOT NULL DEFAULT 0,
    attempted_at INTEGER NOT NULL DEFAULT 0,
    warning TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS drama_tracking (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    series_key TEXT NOT NULL,
    series_json TEXT NOT NULL,
    following INTEGER NOT NULL DEFAULT 0,
    armed INTEGER NOT NULL DEFAULT 0,
    episodes_json TEXT NOT NULL DEFAULT '[]',
    unread_json TEXT NOT NULL DEFAULT '[]',
    checked_at INTEGER NOT NULL DEFAULT 0,
    attempted_at INTEGER NOT NULL DEFAULT 0,
    warning TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 1,
    UNIQUE(user_id,series_key)
);
CREATE INDEX IF NOT EXISTS idx_drama_due ON drama_tracking(following,attempted_at);
"""


USER_SCHEMA_V20 = """
-- Keep unfinished work separate from the public progress record. No provider tokens or download URLs.
CREATE TABLE IF NOT EXISTS subtitle_auto_plans (
    task_id INTEGER PRIMARY KEY REFERENCES subtitle_auto_tasks(id) ON DELETE CASCADE,
    keys_json TEXT NOT NULL,
    min_score INTEGER NOT NULL,
    lang TEXT NOT NULL,
    generation INTEGER NOT NULL DEFAULT 0
);
"""

USER_SCHEMA_V21 = """
-- Immutable alternatives belong to the reader and one revision, not to a film segment.
CREATE TABLE story_chapter_voices (
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    style         TEXT NOT NULL,
    revision      TEXT NOT NULL,
    position      INTEGER NOT NULL CHECK (position > 0),
    pov           TEXT NOT NULL CHECK (pov IN ('male', 'female', 'third')),
    narration     TEXT NOT NULL CHECK (length(narration) BETWEEN 1 AND 4800),
    selected      INTEGER NOT NULL DEFAULT 0 CHECK (selected IN (0, 1)),
    PRIMARY KEY (canonical_key, style, revision, user_id, position, pov)
);
CREATE UNIQUE INDEX chapter_voice_pick
ON story_chapter_voices(canonical_key, style, revision, user_id, position) WHERE selected = 1;
"""

USER_SCHEMA_V22 = """
-- Saved ranges remain regular moment playlist entries. A renamed collection
-- is identified by its role, never by its localized user-facing name.
ALTER TABLE moment_playlists ADD COLUMN quick_save INTEGER NOT NULL DEFAULT 0 CHECK (quick_save IN (0,1));
CREATE UNIQUE INDEX one_quick_collection ON moment_playlists(user_id) WHERE quick_save = 1;
ALTER TABLE moment_playlist_items ADD COLUMN moment_kind TEXT NOT NULL DEFAULT 'segment'
    CHECK (moment_kind IN ('chapter','segment'));
ALTER TABLE moment_playlist_items ADD COLUMN file_revision TEXT NOT NULL DEFAULT '';
CREATE INDEX moment_edition_range ON moment_playlist_items(playlist_id,canonical_key,file_key,start_ms,end_ms);
"""

USER_SCHEMA_V23 = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS download_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL UNIQUE,
    work_key TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    resource_id TEXT NOT NULL DEFAULT '',
    uri TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL,
    provider_plugin TEXT NOT NULL DEFAULT '',
    destination_key TEXT NOT NULL DEFAULT '',
    destination_label TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    sources_json TEXT NOT NULL DEFAULT '[]',
    title TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    migration_hold INTEGER NOT NULL DEFAULT 0,
    legacy_order INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    progress INTEGER,
    not_before INTEGER NOT NULL DEFAULT 0,
    request_id TEXT NOT NULL DEFAULT '',
    remote_id TEXT NOT NULL DEFAULT '',
    account_ref TEXT NOT NULL DEFAULT '',
    folder_id TEXT NOT NULL DEFAULT '',
    checked_at INTEGER NOT NULL DEFAULT 0,
    issue TEXT NOT NULL DEFAULT '',
    item_id INTEGER,
    CHECK (paused IN (0,1) AND migration_hold IN (0,1) AND priority BETWEEN 0 AND 100)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_download_work ON download_tasks(user_id, work_key)
    WHERE state != 'cancelled';
CREATE UNIQUE INDEX IF NOT EXISTS uq_download_resource ON download_tasks(user_id, resource_id)
    WHERE state != 'cancelled' AND resource_id != '';
CREATE UNIQUE INDEX IF NOT EXISTS uq_download_source ON download_tasks(user_id, origin, source_ref)
    WHERE state != 'cancelled' AND source_ref != '';
CREATE UNIQUE INDEX IF NOT EXISTS uq_download_legacy_order ON download_tasks(user_id, provider, legacy_order)
    WHERE legacy_order IS NOT NULL AND state != 'cancelled';
CREATE INDEX IF NOT EXISTS idx_download_pending ON download_tasks(user_id, provider, state, paused, not_before);
CREATE TABLE IF NOT EXISTS download_accounts (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    plugin_id TEXT NOT NULL,
    account_label TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'waiting_login',
    quota_total INTEGER,
    quota_left INTEGER,
    free_bytes INTEGER,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id,provider)
);
CREATE TABLE IF NOT EXISTS download_destinations (
    user_id INTEGER NOT NULL,
    provider TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    destination_key TEXT NOT NULL,
    folder_id TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (user_id,provider,account_ref,destination_key),
    FOREIGN KEY(user_id,provider) REFERENCES download_accounts(user_id,provider) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS download_routes (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    protocol TEXT NOT NULL CHECK (protocol IN ('magnet', 'ed2k')),
    provider TEXT NOT NULL,
    plugin_id TEXT NOT NULL,
    PRIMARY KEY(user_id, protocol)
);
CREATE TABLE IF NOT EXISTS download_receipts (
    user_id INTEGER NOT NULL,
    task_id TEXT NOT NULL REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    state TEXT NOT NULL,
    event TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    PRIMARY KEY (user_id,task_id,revision)
);
"""

USER_SCHEMA_V24 = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS assistant_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('favorite','later','rating')),
    before INTEGER NOT NULL,
    after INTEGER NOT NULL,
    original_stamp TEXT NOT NULL,
    created_at TEXT NOT NULL,
    stale INTEGER NOT NULL DEFAULT 0,
    undone INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_assistant_user_changes ON assistant_changes(user_id,id DESC);
"""
# Invalidate old undo handles even on a manual change back to the same value.
# All clients and migration paths share these three tables.
for _table, _kind in (("favorites", "favorite"), ("watch_later", "later"), ("user_ratings", "rating")):
    for _event, _ref in (("INSERT", "new"), ("UPDATE", "old"), ("DELETE", "old")):
        USER_SCHEMA_V24 += f"""
CREATE TRIGGER IF NOT EXISTS assistant_{_table}_{_event} AFTER {_event} ON {_table}
BEGIN
    UPDATE assistant_changes SET stale=1
    WHERE user_id={_ref}.user_id AND canonical_key={_ref}.canonical_key AND kind='{_kind}' AND stale=0;
END;
"""


USER_SCHEMA_V25 = """
-- Existing work keys, receipts and migration holds remain authoritative.
ALTER TABLE download_tasks ADD COLUMN target_mark TEXT NOT NULL DEFAULT '';
ALTER TABLE download_tasks ADD COLUMN upgrade_grant TEXT NOT NULL DEFAULT '';
ALTER TABLE download_tasks ADD COLUMN original_item_id INTEGER;
CREATE TABLE IF NOT EXISTS download_upgrade_permissions (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plugin_id TEXT NOT NULL,
    target_mark TEXT NOT NULL,
    revision TEXT NOT NULL,
    grant_id TEXT NOT NULL UNIQUE,
    routes_json TEXT NOT NULL DEFAULT '{}',
    next_refresh INTEGER NOT NULL DEFAULT 0,
    last_success INTEGER NOT NULL DEFAULT 0,
    refresh_error INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, plugin_id, target_mark)
);
-- A confirmed, finished copy may precede another edition, never two active orders.
DROP INDEX uq_download_work;
CREATE UNIQUE INDEX uq_download_work ON download_tasks(user_id, work_key)
    WHERE state NOT IN ('cancelled','completed');
CREATE UNIQUE INDEX uq_download_edition ON download_tasks(user_id, work_key, target_mark)
    WHERE state != 'cancelled';
"""


USER_SCHEMA_V26 = """
CREATE TABLE IF NOT EXISTS personal_hidden_metadata (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL,
    canonical_key TEXT NOT NULL,
    hidden_at TEXT NOT NULL,
    PRIMARY KEY (user_id, item_id, canonical_key)
);
"""


USER_SCHEMA_V27 = """
-- Only explicit, post-grant pool selections may enter the restricted dispatcher.
-- Neither old queue rows nor a provider registration constitute a confirmation.
CREATE TABLE IF NOT EXISTS download_selection_permissions (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    grant_id TEXT NOT NULL UNIQUE,
    routes_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS download_confirmations (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    grant_id TEXT NOT NULL,
    pool_item_id INTEGER NOT NULL,
    canonical_key TEXT NOT NULL,
    link_digest TEXT NOT NULL,
    provider TEXT NOT NULL,
    destination_key TEXT NOT NULL,
    confirmed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_download_confirmations_owner ON download_confirmations(user_id,grant_id);
"""


USER_SCHEMA_V28 = """
ALTER TABLE local_copy_jobs ADD COLUMN method TEXT NOT NULL DEFAULT '';
-- Saving a link conveys no dispatch authority. The scheduler never reads this table.
CREATE TABLE IF NOT EXISTS download_saved_links (
    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    resource_id TEXT NOT NULL, uri TEXT NOT NULL, protocol TEXT NOT NULL,
    canonical_key TEXT NOT NULL, title TEXT NOT NULL, source TEXT NOT NULL,
    pool_item_id INTEGER, catalog_id INTEGER, marks_json TEXT NOT NULL, created_at TEXT NOT NULL,
    UNIQUE(user_id,resource_id)
);
CREATE INDEX IF NOT EXISTS idx_saved_links_owner ON download_saved_links(user_id,created_at DESC,id);
-- An additional manual edition is protected by the active work lock and
-- permanent resource lock. Empty target markers are not edition identifiers.
DROP INDEX uq_download_edition;
CREATE UNIQUE INDEX uq_download_edition ON download_tasks(user_id,work_key,target_mark)
    WHERE state != 'cancelled' AND target_mark != '';
-- Only locations explicitly picked from this service and account can be reused.
CREATE TABLE IF NOT EXISTS download_places (
    user_id INTEGER NOT NULL, provider TEXT NOT NULL, account_ref TEXT NOT NULL,
    destination_key TEXT NOT NULL, label TEXT NOT NULL,
    PRIMARY KEY(user_id,provider,account_ref,destination_key),
    FOREIGN KEY(user_id,provider,account_ref,destination_key)
        REFERENCES download_destinations(user_id,provider,account_ref,destination_key) ON DELETE CASCADE
);
-- Rules choose an already authorized storage location, never a receiving service.
CREATE TABLE IF NOT EXISTS download_folder_rules (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL, account_ref TEXT NOT NULL, plugin_id TEXT NOT NULL,
    revision TEXT NOT NULL, rules_json TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id,provider,account_ref)
);
-- Keep the original authorization slot on the task. The resolved location and
-- displayed explanation are immutable for that particular reservation.
CREATE TABLE IF NOT EXISTS download_intents (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source TEXT NOT NULL, decision TEXT NOT NULL, purpose TEXT NOT NULL,
    marks_json TEXT NOT NULL, library TEXT NOT NULL, original_id INTEGER,
    folder_key TEXT NOT NULL, folder_name TEXT NOT NULL, label TEXT NOT NULL,
    rule TEXT NOT NULL, service TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_download_intents_user ON download_intents(user_id,task_id);
-- A configured receiver can change behind an unchanged plugin id.
CREATE TABLE IF NOT EXISTS download_receiver_pins (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    provider TEXT NOT NULL, revision TEXT NOT NULL
);
-- Matching a cloud folder with a media root never grants read, write, or
-- dispatch rights. A changed root invalidates the mapping.
CREATE TABLE IF NOT EXISTS download_inboxes (
    user_id INTEGER NOT NULL, provider TEXT NOT NULL, account_ref TEXT NOT NULL, folder_id TEXT NOT NULL,
    library_id INTEGER NOT NULL, root_digest TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id,provider,account_ref,folder_id),
    UNIQUE(user_id,library_id),
    FOREIGN KEY(user_id,provider) REFERENCES download_accounts(user_id,provider) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS download_matches (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL, library_id INTEGER NOT NULL, root_digest TEXT NOT NULL,
    source_id INTEGER, confirmed_at TEXT
);
"""


USER_SCHEMA_V29 = """
-- Reading receipts only. There is no request, prompt, book text or replayable queue.
CREATE TABLE IF NOT EXISTS reading_jobs (
    ticket TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    canonical_key TEXT NOT NULL,
    style TEXT NOT NULL,
    chapter INTEGER NOT NULL DEFAULT 0,
    revision TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL CHECK(state IN ('writing','ready','failed','interrupted')),
    written INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    seen INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS reading_jobs_owner ON reading_jobs(user_id, updated_at DESC);
"""


USER_SCHEMA_V30 = """
-- Watching one's own files never creates a feed, a subscription or a download.
CREATE TABLE IF NOT EXISTS drama_library_follows (
    user_id INTEGER NOT NULL,
    series_key TEXT NOT NULL,
    seen_json TEXT NOT NULL,
    PRIMARY KEY(user_id,series_key)
);
"""


USER_SCHEMA_V31 = """
CREATE TABLE IF NOT EXISTS personal_source_checks (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL,
    topic TEXT NOT NULL CHECK(topic IN ('clip','location')),
    signature TEXT NOT NULL,
    choice TEXT NOT NULL CHECK(choice IN ('kept','ignored')),
    decided_at TEXT NOT NULL,
    PRIMARY KEY(user_id,source_id,topic)
);
"""


USER_SCHEMA_V32 = """
-- Snapshot per-order authority. A later default change has no right to
-- redirect an older reservation. No credentials or resource URIs here.
CREATE TABLE IF NOT EXISTS download_order_routes (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    grant_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    primary_json TEXT NOT NULL,
    backup_json TEXT NOT NULL,
    rejected_digest TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_order_routes_grant ON download_order_routes(user_id, grant_id);
-- Only the local operator can grant the choice. A preference never authorizes work.
CREATE TABLE IF NOT EXISTS download_batch_choices (
    grant_id TEXT PRIMARY KEY REFERENCES download_upgrade_permissions(grant_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    allowed_json TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    duration TEXT NOT NULL DEFAULT 'next',
    binding TEXT NOT NULL DEFAULT '',
    nonce TEXT NOT NULL,
    last_run TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    last_count INTEGER NOT NULL DEFAULT 0
);
"""


USER_SCHEMA_V33 = """
-- An explicit one-order change. Labels remain private. Do not store URIs or account secrets.
CREATE TABLE IF NOT EXISTS download_target_changes (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    old_provider TEXT NOT NULL, old_folder TEXT NOT NULL, old_binding TEXT NOT NULL,
    new_provider TEXT NOT NULL, new_folder TEXT NOT NULL, new_binding TEXT NOT NULL,
    authority TEXT NOT NULL, changed_at TEXT NOT NULL,
    PRIMARY KEY(user_id,task_id,revision)
);
"""


USER_SCHEMA_V34 = """
-- A subscription may create a personal work, never a row visible to all accounts.
-- Older source/queue rows are read in place. No bulk promotion on upgrade.
CREATE TABLE IF NOT EXISTS personal_works (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    fields_json TEXT NOT NULL DEFAULT '{}',
    credits_json TEXT NOT NULL DEFAULT '{}',
    first_origin TEXT NOT NULL,
    historical INTEGER NOT NULL DEFAULT 0,
    reused INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id,canonical_key)
);
CREATE INDEX IF NOT EXISTS idx_personal_works_recent ON personal_works(user_id,historical,created_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS personal_cast (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    UNIQUE(user_id,name)
);
CREATE TABLE IF NOT EXISTS work_origins (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    channel TEXT NOT NULL,
    origin TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    notes_json TEXT NOT NULL DEFAULT '[]',
    resources_json TEXT NOT NULL DEFAULT '[]',
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY(user_id,canonical_key,channel,origin)
);
CREATE TABLE IF NOT EXISTS work_decisions (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    decision TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    previous_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id,canonical_key)
);
-- Only validated arrival-time evidence. This is never a send permission or a task.
CREATE TABLE IF NOT EXISTS work_prior_choices (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    reference TEXT NOT NULL,
    stage TEXT NOT NULL CHECK(stage IN ('queued','verify','ignored','uncertain')),
    observed_at TEXT NOT NULL,
    PRIMARY KEY(user_id,canonical_key,reference)
);
CREATE TABLE IF NOT EXISTS work_review_cache (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    status TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',
    checked_at INTEGER NOT NULL,
    next_check INTEGER NOT NULL,
    PRIMARY KEY(user_id,canonical_key)
);
CREATE INDEX IF NOT EXISTS idx_review_age ON work_review_cache(user_id,checked_at);
CREATE TABLE IF NOT EXISTS work_review_options (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 0,
    source_revision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_unresolved (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reference TEXT NOT NULL,
    channel TEXT NOT NULL,
    reason TEXT NOT NULL,
    title TEXT NOT NULL,
    seen_at TEXT NOT NULL,
    PRIMARY KEY(user_id,reference)
);
CREATE INDEX IF NOT EXISTS idx_pool_user_work ON subscription_pool_items(user_id, canonical_key, decision);
"""

USER_SCHEMA_V35 = """
-- Supplemental evidence only. Keep old unresolved rows until the owner confirms an identity.
CREATE TABLE IF NOT EXISTS work_issue_details (
    user_id INTEGER NOT NULL,
    reference TEXT NOT NULL,
    origin TEXT NOT NULL,
    suggested TEXT NOT NULL,
    resolved_key TEXT NOT NULL DEFAULT '',
    resolved_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id,reference),
    FOREIGN KEY (user_id,reference) REFERENCES work_unresolved(user_id,reference) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_issue_time ON work_unresolved(user_id,seen_at DESC,reference);
CREATE INDEX IF NOT EXISTS idx_origin_label ON work_origins(user_id,channel,origin,canonical_key);
"""

USER_SCHEMA_V36 = """
-- The owner explicitly checked a failed/cancelled cloud attempt. No replayable URI.
CREATE TABLE IF NOT EXISTS download_recoveries (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    provider TEXT NOT NULL, request_id TEXT NOT NULL, remote_id TEXT NOT NULL,
    binding TEXT NOT NULL, resource_id TEXT NOT NULL, prior_progress INTEGER,
    prior_library_id INTEGER, prior_root_digest TEXT,
    confirmed_at TEXT NOT NULL,
    PRIMARY KEY(user_id,task_id,revision),
    UNIQUE(user_id,provider,request_id)
);
"""


USER_SCHEMA_V37 = """
-- One bounded rolling observation per order. No links, external names or provider payloads.
CREATE TABLE IF NOT EXISTS download_observations (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    binding TEXT NOT NULL, phase TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'unknown',
    checked INTEGER NOT NULL DEFAULT 0, sampled INTEGER NOT NULL DEFAULT 0,
    advanced INTEGER NOT NULL DEFAULT 0, baseline INTEGER NOT NULL DEFAULT 0,
    percent REAL, received INTEGER, misses INTEGER NOT NULL DEFAULT 0,
    retry_after INTEGER NOT NULL DEFAULT 0, lease TEXT NOT NULL DEFAULT '', lease_until INTEGER NOT NULL DEFAULT 0
);
-- One latest complete snapshot per declared execution queue, scoped to a single principal.
CREATE TABLE IF NOT EXISTS download_queue_evidence (
    user_id INTEGER NOT NULL, provider TEXT NOT NULL, scope TEXT NOT NULL,
    sampled INTEGER NOT NULL, since INTEGER NOT NULL, flow TEXT NOT NULL,
    capacity INTEGER NOT NULL, occupied INTEGER NOT NULL, members TEXT NOT NULL,
    PRIMARY KEY(user_id,provider),
    FOREIGN KEY(user_id,provider) REFERENCES download_accounts(user_id,provider) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS download_cancel_requests (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    binding TEXT NOT NULL, scope TEXT NOT NULL, status TEXT NOT NULL,
    requested INTEGER NOT NULL
);
"""

USER_SCHEMA_V38 = """
-- Separate ownership evidence from download_matches: an independent import
-- satisfies a goal, but cannot acknowledge who delivered that file.
CREATE TABLE IF NOT EXISTS download_inventory_reviews (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rule INTEGER NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
    reason TEXT NOT NULL DEFAULT '', checked INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0,
    source_id INTEGER, item_id INTEGER, evidence TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '', outcome_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_inventory_review_due ON download_inventory_reviews(status,due,checked,user_id,task_id);
CREATE INDEX IF NOT EXISTS idx_download_review_key ON download_tasks(canonical_key,user_id)
    WHERE state='needs_review';
CREATE INDEX IF NOT EXISTS idx_download_review_history ON download_tasks(id) WHERE state='needs_review';
CREATE INDEX IF NOT EXISTS idx_download_claimed_source ON download_matches(source_id) WHERE source_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS download_inventory_cursor (
    rule INTEGER PRIMARY KEY, catalog_seq INTEGER NOT NULL DEFAULT 0,
    history_id INTEGER NOT NULL DEFAULT 0, history_through INTEGER NOT NULL, history_done INTEGER NOT NULL DEFAULT 0
);
-- The original intent can be created after the work was already indexed.
CREATE TRIGGER IF NOT EXISTS inventory_task_new AFTER INSERT ON download_tasks
WHEN NEW.state='needs_review' AND NEW.migration_hold=0 AND NEW.paused=0 AND NEW.request_id<>''
BEGIN
    INSERT INTO download_inventory_reviews(task_id,user_id,rule,revision)
    VALUES(NEW.task_id,NEW.user_id,1,NEW.revision) ON CONFLICT(task_id) DO NOTHING;
END;
CREATE TRIGGER IF NOT EXISTS inventory_task_changed
AFTER UPDATE OF state,revision,paused,migration_hold,request_id ON download_tasks
WHEN NEW.state='needs_review' AND NEW.migration_hold=0 AND NEW.paused=0 AND NEW.request_id<>''
BEGIN
    INSERT INTO download_inventory_reviews(task_id,user_id,rule,revision)
    VALUES(NEW.task_id,NEW.user_id,1,NEW.revision)
    ON CONFLICT(task_id) DO UPDATE SET rule=1,revision=NEW.revision,status='pending',failures=0,due=0
      WHERE status!='archived';
END;
CREATE TRIGGER IF NOT EXISTS inventory_task_closed AFTER UPDATE OF state,paused,migration_hold ON download_tasks
WHEN OLD.state='needs_review' AND (NEW.state!='needs_review' OR NEW.paused OR NEW.migration_hold)
     AND NEW.issue!='owned_unconfirmed'
BEGIN
    DELETE FROM download_inventory_reviews WHERE task_id=NEW.task_id AND status!='archived';
END;
"""

USER_SCHEMA_V39 = """
-- A checked subscription snapshot is personal, independent of the download queue.
CREATE TABLE IF NOT EXISTS work_sync_sources (
    scope TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plugin_id TEXT NOT NULL, job_id TEXT NOT NULL, origin TEXT NOT NULL,
    health TEXT NOT NULL DEFAULT 'cache_only', observed INTEGER NOT NULL DEFAULT 0,
    upstream INTEGER NOT NULL DEFAULT 0, returned INTEGER NOT NULL DEFAULT 0,
    complete INTEGER NOT NULL DEFAULT 0, imported INTEGER NOT NULL DEFAULT 0,
    retry_at INTEGER NOT NULL DEFAULT 0, expires INTEGER NOT NULL DEFAULT 0,
    refresh_after INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0, snapshot TEXT NOT NULL DEFAULT '',
    receipt TEXT NOT NULL DEFAULT '{}', generation INTEGER NOT NULL DEFAULT 0,
    progress TEXT NOT NULL DEFAULT '{}', last_job TEXT NOT NULL DEFAULT '',
    UNIQUE(user_id,origin), UNIQUE(plugin_id,job_id)
);
CREATE TABLE IF NOT EXISTS work_sync_entries (
    scope TEXT NOT NULL REFERENCES work_sync_sources(scope) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL, outcome TEXT NOT NULL,
    historical INTEGER NOT NULL, changed INTEGER NOT NULL, missing_since INTEGER NOT NULL DEFAULT 0,
    link_count INTEGER NOT NULL, held INTEGER NOT NULL, losses TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(scope,canonical_key)
);
CREATE INDEX IF NOT EXISTS idx_work_sync_changed ON work_sync_entries(scope,historical,changed DESC);
-- One verified but unfinished delivery per subscription. Resumption never
-- depends on being able to fetch the same network page a second time.
CREATE TABLE IF NOT EXISTS work_sync_pending (
    scope TEXT NOT NULL REFERENCES work_sync_sources(scope) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL, payload BLOB NOT NULL, PRIMARY KEY(scope,ordinal)
);
-- Keep only the most recent bounded change set. A rollback must compare each
-- post-image, with newer decisions taking precedence.
CREATE TABLE IF NOT EXISTS work_sync_undo (
    scope TEXT NOT NULL REFERENCES work_sync_sources(scope) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL, before_image BLOB NOT NULL, after_hash TEXT NOT NULL,
    PRIMARY KEY(scope,canonical_key)
);
"""

USER_SCHEMA_V40 = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS download_rotation_rules (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL, pin TEXT NOT NULL, after_id INTEGER NOT NULL,
    backup INTEGER NOT NULL, enabled INTEGER NOT NULL,
    next_check INTEGER NOT NULL DEFAULT 0, strikes INTEGER NOT NULL DEFAULT 0,
    last_flow TEXT NOT NULL DEFAULT '', last_task TEXT NOT NULL DEFAULT '',
    successors TEXT NOT NULL DEFAULT '[]', token TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(user_id,provider)
);
CREATE TABLE IF NOT EXISTS download_lane_samples (
    user_id INTEGER NOT NULL, provider TEXT NOT NULL,
    pin TEXT NOT NULL, sampled INTEGER NOT NULL, since INTEGER NOT NULL, flow TEXT NOT NULL,
    busy INTEGER NOT NULL, waiting INTEGER NOT NULL, members TEXT NOT NULL,
    PRIMARY KEY(user_id,provider),
    FOREIGN KEY(user_id,provider) REFERENCES download_accounts(user_id,provider) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS download_rotations (
    task_id TEXT PRIMARY KEY REFERENCES download_tasks(task_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL, provider TEXT NOT NULL, binding TEXT NOT NULL, pin TEXT NOT NULL,
    requested INTEGER NOT NULL, outcome TEXT NOT NULL,
    backup INTEGER NOT NULL, previous_attempt TEXT NOT NULL, remote_digest TEXT NOT NULL,
    original_id TEXT NOT NULL, original_request TEXT NOT NULL, original_folder TEXT NOT NULL,
    checked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_rotation_outcome ON download_rotations(user_id,provider,outcome);
CREATE TABLE IF NOT EXISTS download_stop_evidence (
    task_id TEXT PRIMARY KEY REFERENCES download_rotations(task_id) ON DELETE CASCADE,
    cloud_digest TEXT NOT NULL UNIQUE, observed INTEGER NOT NULL,
    receipt_digest TEXT NOT NULL
);
"""

USER_SCHEMA_V41 = """
CREATE TABLE IF NOT EXISTS local_copy_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
    created_at TEXT NOT NULL, target_name TEXT NOT NULL, selection_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_copy_batches_owner ON local_copy_batches(user_id,id);
CREATE TABLE IF NOT EXISTS local_copy_interruptions (
    job_id TEXT NOT NULL, user_id INTEGER NOT NULL, generation INTEGER NOT NULL,
    failure TEXT NOT NULL, happened_at TEXT NOT NULL,
    PRIMARY KEY (user_id,job_id,generation)
);
CREATE TRIGGER IF NOT EXISTS local_copy_interruption AFTER UPDATE OF state ON local_copy_jobs
WHEN NEW.state IN ('failed','paused') AND NEW.failure!='' AND OLD.state!=NEW.state
BEGIN
    INSERT OR IGNORE INTO local_copy_interruptions(job_id,user_id,generation,failure,happened_at)
    VALUES(NEW.job_id,NEW.user_id,NEW.generation,NEW.failure,NEW.updated_at);
END;
CREATE TRIGGER IF NOT EXISTS local_copy_forget_interruptions AFTER DELETE ON local_copy_jobs
BEGIN
    DELETE FROM local_copy_interruptions WHERE user_id=OLD.user_id AND job_id=OLD.job_id;
END;
"""

USER_SCHEMA_V42 = """
CREATE TABLE IF NOT EXISTS subtitle_sidecars (
    subtitle_id TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    source_id INTEGER NOT NULL,
    library_key TEXT NOT NULL,
    path_tag TEXT NOT NULL,
    filename TEXT NOT NULL,
    PRIMARY KEY (subtitle_id, canonical_key, source_id, filename),
    FOREIGN KEY (subtitle_id, canonical_key) REFERENCES subtitle_item(subtitle_id, canonical_key)
        ON DELETE CASCADE ON UPDATE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_subtitle_sidecars_item ON subtitle_sidecars(canonical_key,source_id);
"""

USER_SCHEMA_V43 = """
CREATE TABLE IF NOT EXISTS gallery_runs (
    owner INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    mode TEXT NOT NULL, allow_new INTEGER NOT NULL DEFAULT 0,
    generation INTEGER NOT NULL DEFAULT 1, reason TEXT NOT NULL DEFAULT '',
    due INTEGER NOT NULL DEFAULT 0, stats TEXT NOT NULL DEFAULT '{}',
    epoch INTEGER NOT NULL DEFAULT 0, spent INTEGER NOT NULL DEFAULT 0,
    work_seconds REAL NOT NULL DEFAULT 0, analyzed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS gallery_links (
    owner INTEGER NOT NULL REFERENCES gallery_runs(owner) ON DELETE CASCADE,
    item INTEGER NOT NULL, work TEXT NOT NULL, ref TEXT NOT NULL, stamp TEXT NOT NULL,
    source TEXT NOT NULL, model TEXT NOT NULL, digest TEXT NOT NULL,
    data BLOB, evidence TEXT NOT NULL, checked INTEGER NOT NULL,
    PRIMARY KEY(owner,item,work,ref)
);
"""

USER_SCHEMA_V44 = """
BEGIN IMMEDIATE;
CREATE TABLE radar_catalogue (
    user_id INTEGER NOT NULL,
    target TEXT NOT NULL, number TEXT NOT NULL, site TEXT NOT NULL,
    title TEXT NOT NULL, released TEXT NOT NULL, folded INTEGER NOT NULL,
    version TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id,target,number,site)
) WITHOUT ROWID;
CREATE TRIGGER radar_catalogue_user_removed AFTER DELETE ON users BEGIN
    DELETE FROM radar_catalogue WHERE user_id=OLD.id;
END;
CREATE TRIGGER radar_catalogue_subscription_removed AFTER DELETE ON radar_subscriptions
WHEN OLD.kind='actor' BEGIN
    DELETE FROM radar_catalogue WHERE user_id=OLD.user_id AND target=OLD.target_value;
END;
CREATE TRIGGER radar_catalogue_follow_removed AFTER DELETE ON radar_follows
WHEN NOT EXISTS(SELECT 1 FROM radar_subscriptions
    WHERE user_id=OLD.user_id AND kind='actor' AND target_value=OLD.actor_key)
BEGIN
    DELETE FROM radar_catalogue WHERE user_id=OLD.user_id AND target=OLD.actor_key;
END;
"""

USER_SCHEMA_V45 = """
BEGIN IMMEDIATE;
CREATE TABLE radar_card_media (
    user_id INTEGER NOT NULL, target TEXT NOT NULL, number TEXT NOT NULL,
    data_json TEXT NOT NULL CHECK(length(data_json)<=12288),
    PRIMARY KEY(user_id,target,number)
) WITHOUT ROWID;
CREATE TRIGGER radar_media_removed AFTER DELETE ON radar_catalogue
WHEN NOT EXISTS(SELECT 1 FROM radar_catalogue
    WHERE user_id=OLD.user_id AND target=OLD.target AND number=OLD.number)
BEGIN
    DELETE FROM radar_card_media WHERE user_id=OLD.user_id AND target=OLD.target AND number=OLD.number;
END;
"""

USER_SCHEMA_V46 = """
CREATE TABLE IF NOT EXISTS user_satisfactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    canonical_key TEXT NOT NULL,
    marked_date   TEXT NOT NULL,
    local_hour    INTEGER NOT NULL DEFAULT -1,
    position_sec  REAL NOT NULL DEFAULT 0,
    duration_sec  REAL NOT NULL DEFAULT 0,
    source_id     INTEGER NOT NULL DEFAULT 0,
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_user_satisfactions_user_ck ON user_satisfactions(user_id, canonical_key, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_satisfactions_user_date ON user_satisfactions(user_id, marked_date DESC);
"""

USER_MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "M1 initial user.db schema with user_id=1 reservation & full 30+ legacy tables", USER_SCHEMA_V1),
    (2, "M3 caretaker SLA watchdog, smart/moment playlists, magnet/ed2k sniffer, 6-slot plugins, shorts feedback", USER_SCHEMA_V2),
    (3, "M3.5 self_facets, banner_ok, img_dims, name_pinyin, subtitle workbench queue/tasks, QR login, user preferences", USER_SCHEMA_V3),
    (4, "Auto-Ingest Flywheel persistent pipeline queue, daily digest ledger & dir mtime cache", USER_SCHEMA_V4),
    (5, "Subscription Pool per-channel dispatch_mode & auto_push_filters config", USER_SCHEMA_V5),
    (6, "Emby-grade multi-user profile, library scoping, capability switches & per-user LLM budget tracking", USER_SCHEMA_V6),
    (7, "5D Follow Radar subscriptions & 7-day AI Stage SSE remote canvas snapshots", USER_SCHEMA_V7),
    (8, "Actor links, radar providers and paced cloud directory index", USER_SCHEMA_V8),
    (9, "Persistent curated and external creator discovery catalog", USER_SCHEMA_V9),
    (10, "Annotation provenance and per-source timeline lookup", USER_SCHEMA_V10),
    (11, "Account-scoped radar results and per-target polling history", USER_SCHEMA_V11),
    (12, "Source-bound playback progress and saved moments", USER_SCHEMA_V12),
    (13, "Owner-scoped manual library saves", USER_SCHEMA_V13),
    (14, "Private source clues and explicit delivery receipts", USER_SCHEMA_V14),
    (15, "First observation and explicit personal acknowledgements", USER_SCHEMA_V15),
    (16, "Record the original edition of personal stills and timed notes", USER_SCHEMA_V16),
    (17, "Keep each account's own labels separate from shared catalog tags", USER_SCHEMA_V17),
    (18, "Personal short series sources and follows", USER_SCHEMA_V18),
    (19, "Public short drama directories and per-account verified episodes", USER_SCHEMA_V19),
    (20, "Resumable subtitle batches with per-item progress", USER_SCHEMA_V20),
    (21, "Reader-owned chapter perspectives bound to a saved manuscript", USER_SCHEMA_V21),
    (22, "Save chapters and video ranges with their exact edition", USER_SCHEMA_V22),
    (23, "Per-account download queue, destinations and provider receipts", USER_SCHEMA_V23),
    (24, "Last twenty assistant changes to personal saves and ratings", USER_SCHEMA_V24),
    (25, "Owner grants and exact editions for requested upgrades", USER_SCHEMA_V25),
    (26, "Personal list of hidden metadata without an owned source", USER_SCHEMA_V26),
    (27, "Separate per-task confirmations from automatic download grants", USER_SCHEMA_V27),
    (28, "Personal saved links, explicit destination rules and immutable transfer decisions", USER_SCHEMA_V28),
    (29, "Personal writing progress and receipts, never replay paid requests", USER_SCHEMA_V29),
    (30, "Per-user local series arrivals, independent of discovery feeds", USER_SCHEMA_V30),
    (31, "Reversible personal review of a specific source and revision", USER_SCHEMA_V31),
    (32, "Bind approved download routes and refusals to an individual task", USER_SCHEMA_V32),
    (33, "Record explicit destination changes for provably unsent tasks", USER_SCHEMA_V33),
    (34, "Scoped subscription works, origins and independent personal decisions", USER_SCHEMA_V34),
    (35, "Trace unresolved source identities without importing ambiguous metadata", USER_SCHEMA_V35),
    (36, "Retain prior receipts on owner-confirmed cloud failure", USER_SCHEMA_V36),
    (37, "Per-attempt progress, live queue evidence and explicit remote cancellation", USER_SCHEMA_V37),
    (38, "Durable local checks for unresolved cloud requests", USER_SCHEMA_V38),
    (39, "Verified subscription snapshots and resumable scoped discovery", USER_SCHEMA_V39),
    (40, "Bounded queue samples and owner-approved per-order fallback", USER_SCHEMA_V40),
    (41, "Owner scoped local save batches and interrupted attempts", USER_SCHEMA_V41),
    (42, "Bind cached sidecar tracks to their library and source", USER_SCHEMA_V42),
    (43, "Reversible gallery evidence and owner maintenance", USER_SCHEMA_V43),
    (44, "Keep actor catalogue evidence separate from alert decisions", USER_SCHEMA_V44),
    (45, "Retain bounded actor card artwork with the source catalogue", USER_SCHEMA_V45),
    (46, "Personal satisfaction cumulative check-ins for stats and short-watch calibration", USER_SCHEMA_V46),
]
