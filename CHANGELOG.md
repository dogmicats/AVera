# Changelog (Development Ledger)

All notable engineering changes to AVera are recorded here with exact completion timestamps.
User-facing release notes are maintained separately in `CHANGELOG.user.md`.

## [0.2.0-m2] - 2026-12-09 18:02

> 影响前序版本：① 修复 Web 播片 Remux 中 `ffmpeg stderr=PIPE` 管道阻塞死锁高危隐患（改为 `stderr=DEVNULL`）；② 重构洗版回收站为**源媒体库同卷 `.avera_recycle/` 毫秒原子移动**（`os.replace` 杜绝跨盘拖爆 SSD、`LocalDirProvider` 自动跳过 `.avera_recycle/`），并在 `:ro` 只读挂载下捕获 `EROFS/EACCES` 返回人话指引与一键导出待删清单（`GET /api/v1/quality/redundant/export`）；③ 升级裁图至 **v3（OpenCV YuNet 227KB MIT 神经人脸检测器 + 零依赖兜底）**，22/22 实测封面人脸 100% 精准居中；④ 刮削源扩展至 17 路多源矩阵，补齐红队收口三项修复（`normalize_iso_date` 严格校验并跳过 `0000-00-00` 占位日期、`LocalDirProvider` 扫盘接入 `AffixLearner` 自动累计命中次数、`recompute_from_cache(persist=True)` 保护已有本地裁图不被远程链接覆盖），并按 `DESIGN_UI_RULES.md §2.1` 上线片库卡片展示标题自定义（默认 `番号 · 翻译标题 · 演员`）。

### Added (M2 · 自研抗脆弱刮削与治理引擎)
- Schema v2 (`server/db/schema.py`): `learned_affix_rules`, `scrape_triage_inbox`, `scraper_source_health`, `rule_pack_versions`, `recycle_bin_records` (automatically snapshotted before upgrade by M1 `DatabaseManager`).
- Hot-reloadable scraper rule packs (`server/scraper/rule_packs.py` + `default_rules.json`) with schema validation, version history, and automatic rollback on failure.
- Affix self-learning parser (`server/scraper/affix_learner.py`): learns unknown download-site ad prefixes/suffixes on user correction and reapplies them automatically.
- Declarative Tier 0/1/2 Field Registry (`field_registry.py`), per-source exponential-backoff Circuit Breaker (`circuit_breaker.py`), extensible adapters (`r18dev`, `javbus`, `javdb`, brand-routed `giga`, `metatube`), and 6-stage Canonical Normalizer (`normalizer.py` + `cropper.py` face/subject-aware smart poster cropping, actor canonicalization, tag denoising & synonym merging).
- Scrape Triage Inbox (`triage.py`) with Actionable Fix Quadruple, 3-second manual fix + affix learning, non-standard archiving, and secret-stripped diagnostic bundle export.
- Unified LLM Core (`server/ai/llm_core.py`) enforcing all 7 hard fuses (dual-pool daily budget, `thinking: disabled` + `max_tokens<=2048`, 401/402/403 strike-1 trip & 3-strike breaker, per-item idempotency, 25k input cap, serial concurrency=1, transparent `llm_usage_log` + emergency pause) + Metadata Backfill Translator (`translator.py`) inheriting legacy kana-density thresholds, anti-repetition Sakura retry prompt, and permanent `sha256` cache.
- Multi-source on-demand trailer streaming proxy (`trailers.py`) prioritizing non-geo-blocked sources over DMM, hidden by default (`trailers.enabled=false`).
- Smart Quality Upgrade & Multi-Version Manager (`quality.py`): deterministic quality ladder (cracked/uncensored > Chinese sub > 4K/high-res), multi-disc `CD1/CD2` protection, explicit confirmation guard, and recoverable recycle bin with one-click restore.
- M2 REST endpoints (`server/api/v1/m2_router.py`) and product-grade Web Console panels (`刮削与纠偏` & `洗版与补译`).

## [0.1.0-m1] - 2026-12-09 17:02

> 影响前序版本：Web 控制台四个标签页全部按真实 NAS/单机场景重构，并替换顶栏与浏览器图标为旧仓原版 `1024×1024` 3D 蔷薇丝带 `A` 图标——①「从旧版搬家」对齐真实双目录（`amane/data` + `amane-user/data`）与三步解锁向导；②「片库与接入」改为右上角展开式动态表单（切 Emby/Jellyfin 自动露出 API 密钥与用户名）+ 标准海报卡片；③「网络与路径」改为 4 张独立通道卡片（含第 3 通道特定锁区站点）+ 各自测通 + 可选路径对照表；④「备份与清理」新增服务器热备列表、浏览器直接下载/上传恢复、一键撤销恢复与中文清理摘要。

### Added (Engineering Governance & UI Rules Alignment)
- FUSE / SMB / CloudDrive2 mount-safe filesystem probe (`server/providers/fs_probe.py`): distinguishes confirmed `ENOENT` from transient `ENOTCONN`/`EIO`/`ESTALE` disconnects so cloud-mount hiccups never falsely mark library items offline.
- Unified server-side `compute_marks()` (`无码 > 破解 > 流出 > 中字 > 4K`) across `/api/v1/catalog/*` and `/api/user/*`, paired with a single shared Web `renderMarkBadges` / `renderFilmCard` component (`apps/web/app.js`).
- Governance CLI suite: `tools/parallel_lock.py` (cross-worktree shared atomic lock with token verify), `tools/device_gate.py` (fail-safe cross-session device gate), `tools/regress_api.py` (Layer-1 graded read-only smoke), `tools/cleanup_local.py` (dry-run local cache cleanup).
- Living developer context indexes under `docs/ai-context/` (`MODULE_MAP.md` with film-page registry, `API_CONTRACTS.md`, `ARCHITECTURE_DECISIONS.md`, `CURRENT_STATE.md`).

### Added (M0 · 创世建制)
- Monorepo foundation: `LICENSE` (MIT), `.gitignore`, `VERSION`, `pyproject.toml`, `deploy/` (`Dockerfile`, `compose.dev-sandbox.yml` on `:8780` with `:ro` mounts, `compose.standalone.yml`).
- Visual single source of truth `packages/design-tokens/tokens.json` distilled from legacy `Theme.ets` + `EdgeLight.ets`, with `tools/gen_tokens.py` generating `tokens.css`, `ThemeTokens.ets`, and `avera_tokens.dart` (+ `--check` CI gate).
- Engineering gates: `tools/check_secrets.py` + `pre-push` hook installer, `tools/check_version.py` (enforcing §5.3 plain-language `CHANGELOG.user.md`), `tools/check_frozen.py` + `tools/frozen_manifest.json`, `.github/workflows/ci.yml`.
- API contract & Golden regression baseline under `packages/api-schema/`.

### Added (M1 · 双库大脑、三源底座与无痛迁移)
- `server/` unified FastAPI + Uvicorn backend with hot/cold directory decoupling (`/data/db` vs `/data/assets`), 4-channel split proxy router (`local_direct`, `scraper_proxy`, `site_proxy`, `ai_proxy`) with per-channel connectivity tests, and cross-environment `PathMapper`.
- Dual WAL SQLite architecture (`catalog.db` + `user.db`, `busy_timeout=10000`) keyed by `canonical_key` with multi-version `catalog_sources`, `user_id DEFAULT 1` reservation on all user tables, FTS5 search index, and CJK/pinyin/alias dictionaries inherited from legacy `amane-user/data/`.
- Three read-only media providers: `LocalDir/NFO/STRM` (with `.strm` zero-ffprobe risk guard, multi-part `CD1/CD2` merging, offline ghost retention), `Emby/Jellyfin` bridge, and `LegacyAmane` (`amane.db` WAL/immutable-safe reader).
- Security base: Session Cookie (`HttpOnly` + `SameSite=Strict`) + CSRF/Origin checks, `admin`/`viewer` RBAC, IP 5-fail 15-min `429` lockout, device session management & revocation, short-lived read-only HMAC signed media URLs, write-only masked secrets, and zero `?token=` query auth.
- Derived asset version contract (§4.5): multi-level WebP thumbnail pipeline (`thumb_sm`/`thumb_md`/`orig`) bound to `THUMB_ASSET_VERSION` (`?v=1` + `X-AVera-Asset-Version` + stale version purge + LRU quota) and unified retention pruning across hot backups, `pre_import`, and `pre_upgrade` snapshots.
- Direct Play (`Range`/`206`) & Web Direct Stream Remux (`ffmpeg -c:v copy -c:a aac`).
- Lossless Legacy Amane Migration Engine (`server/db/migrate_v3.py` + `/api/v1/migration/*` + Web Migration Wizard) supporting Step 1 Dry-Run, Step 2 Idempotent Full Migration (30+ tables, manual overrides -> `locked_fields`, subtitles/covers/resources, AI assets, `translations.db`, `pending_pick` -> subscription pool/tombstone ledger), and Step 3 repeatable `--incremental` catch-up.
- Automatic SQLite Online Backup hot snapshots, portable `canonical_key` export/import/rollback, and mandatory pre-upgrade schema snapshots with automatic rollback on failure.
- `/api/v1/*` API surface, `/api/user/*` compatibility layer, obsidian-glass Web Migration & Sandbox Console (`apps/web/`), and live `:8780` sandbox smoke runner (`tools/smoke_sandbox.py`).
