# AVera 核心接口契约速查（活索引）

> 权威机器定义：`packages/api-schema/openapi-v1.json`（M3.5.1 封板后实时导出）；Golden 回归基准：`packages/api-schema/golden/compat_golden.json`。

## 1. 认证、CORS 与安全基线
- **跨域（CORS）**：受控放行 `tauri://localhost`、`http(s)://tauri.localhost`、`http://localhost:5173/1420` 及 `AVERA_CORS_ORIGINS` 自定义源（`allow_credentials=True` 严禁 `*`），允许 `Authorization` / `X-AVera-CSRF` / `Content-Type` / `Range`，暴露 `Content-Range` / `Accept-Ranges` / `Content-Length` / `ETag`。
- **认证方式**：Web 走 `HttpOnly + SameSite=Strict` Cookie（`avera_session`）+ 精确 Netloc `Origin` & `X-AVera-CSRF`；原生端/CLI 走 `Authorization: Bearer <token>`；移动端支持短码扫码登录 `POST /api/v1/auth/qr/{create,approve}` + 一次性 `GET /api/v1/auth/qr/poll`。
- **永久禁用**：任何请求携带 `?token=` 一律返回 `401`。
- **防爆破与最小权限**：同 IP（仅显式 `trusted_proxies` 解析 `X-Forwarded-For`）连续 5 次失败返回 `429` + `Retry-After: 900`（锁定期过期后自动清零重计）；`mcp:read` 令牌仅限 `/mcp` 或 `GET/HEAD`，`userscript` 令牌仅限 `check-batch` / `pool/import-batch` / `capabilities` / `health`。

## 2. 媒体签名、公开图片代理与影片契约（`DESIGN_UI_RULES.md §2`）
- **分桶量化签名**：
  - 图片与静态派生资产：`ttl=86400s, bucket=21600s`（同一 6h 窗口 `exp`/`sig` 恒定，保障浏览器/`ImgCache.ets`/`CachedNetworkImage` 缓存与 `ETag/304` 命中）。
  - 视频直连/Remux 与预告片流：`ttl=43200s (12h), bucket=3600s`（根治 60 分钟长片断流）。
- **零裸路径图片代理**：详情、剧照、演员写真/剧照/衣橱、视觉频道、反差盲盒、三维搜片、高光截帧、雪碧图全部经 `public_image_url()` 转为匿名可直拉的签名 URL（`/api/v1/media/asset`、`/api/v1/media/proxy`、`/api/v1/media/{photo,highlights,preview,tempcover,studio-logo}` 与 `/img` 兼容），带 SSRF 私网拦截与源站防盗链 Referer。
- **列表与详情统一字段**：
  - 统一由服务端 `compute_marks()` 输出 `marks`（含油猴 `POST /api/v1/catalog/check-batch`）；列表卡片封面遵循 `cover_override > meta_override.cover > poster_path > temp_cover`；
  - `POST /api/v1/user/history` 同步喂给 14 报表观影统计引擎；
  - `GET/PUT /api/v1/user/preferences` 动态对齐 `tokens.json` 8 套主题（`rose/violet/indigo/teal/mint/amber/coral/graphite`），`card_title_fields` 含 `series`/`year`/`release_date`，独立记忆 `grid_columns (2..4)` 与 `still_columns (1..4)`；
  - `trailers` 默认 `[]`；开启后统一下发签名 `/api/v1/media/trailer/{canonical_key}?i=...&exp=...&sig=...`。

## 3. AI 体验、完整字幕工作台与参数兼容契约（M3.5.1 封板超集）
- **AI 体验**：`GET/POST /api/v1/search/smart`（支持 `drop_chips` 与结构化 `parsed_chips`）、`GET /api/v1/search/recommendations`、`GET /api/v1/ai/plot-tags` & `/scenes`、`GET /api/v1/ai/vision/status`、`POST /api/v1/ai/vision/backfill`、`POST /api/v1/ai/stills/similar`、`GET /api/v1/ai/chapters`、`POST /api/v1/ai/chapters/backfill`、`GET/POST/DELETE /api/v1/llm/profiles`（+ `/activate`）、`POST /api/v1/radar/state`、`GET /api/v1/shorts/feed`（默认过滤离线/网盘、含 `start_sec`/`duration_sec` 与可播签名流）。
- **字幕工作台与备份**：`/api/v1/subtitles/*` 与 `/api/v1/subtitle/{sid}`（支持 HMAC/`?ct=`）已与 `/api/user/*` 完全对齐（含 URL SSRF 拦截、硬字幕默认 `analysis_only=1`、异步可取消批量任务）；`POST /api/v1/backup/import` 完整透传全部 11 类用户资产表。
- **高危参数兼容**：`storage/clean` 同时兼容 `age_days | days`（畸形非空值必返 `400` 防误全删）；`highlights/{id}/snap` 兼容 `t | ms`；`stills/like` 兼容 `canonical_key | id | metadata_id` 与 `liked | like`；`actors`/`facets/{kind}` 兼容 `search | q` 与 `sort_by | sort`。
- **新片入库全自动飞轮（`DESIGN_CARETAKER_ECOSYSTEM.md §1.5`）**：
  - `GET/PUT /api/v1/ingest/pipeline/config`（四棒 `stage1_scrape`/`stage2_warmup`/`stage3_subtitle`/`stage4_ai` 独立 `immediate | night_only | off`、夜间时间窗、`auto_scan_enabled`/`auto_scan_interval_sec`、`subtitle_min_score`）与 `GET /api/v1/ingest/pipeline/status`（运行态、各状态队列计数、今日统计与最近任务）；
  - `POST /api/v1/libraries/{library_key}/notify`（`admin` 或 `api`/`curate` 范围令牌，支持 `subpath` 精准单目录增量发现与防路径穿越，专为网盘挂载/下载器 Webhook 设计；支持可选 `sync=true`）；
  - `GET /api/v1/caretaker/digest` 增补 `flywheel_today`（`new_ingested`/`auto_scraped`/`auto_subtitled`/`auto_chapters`/`auto_translated`/`auto_organized`/`pool_fulfilled`/`upgrade_candidates`/`triage_routed`/`open_triage_count`）与 `flywheel_queue`。
- **订阅池分池策略、批量决策与 MCP 插件共创（`DESIGN_CARETAKER_ECOSYSTEM.md §2/§5.2/§6.2`）**：
  - `GET/PUT /api/v1/pool/channels` 与 `PUT /api/v1/pool/channels/{channel}`：管理 5 内置频道与自定义子池（`custom:<slug>` / `<slug>`）的 `dispatch_mode`（`manual_review` | `auto_push`）与 `auto_push_filters`（`blocked_keywords`、`skip_compilations`、`max_per_run`、`require_links`）；
  - `POST /api/v1/pool/items/batch-decide`：多选批量执行 `want | tombstone | defer` 及可选 `trigger_action` 插件动作，逐条返回回执；
  - `POST /mcp` 工具面扩至 17 项：新增 `get_plugin_sdk_spec`（`read`）、`write_plugin_draft`（`admin`，受 `AVERA_MCP_ALLOW_PLUGIN_WRITE=1` 默认关闭与 `dry_run=true` 两段确认 + `format:"password"` 校验保护）、`test_plugin_sandbox`（`admin`）与 `reload_plugins`（`admin`）。
- **零配置局域网自动发现（`DESIGN_CLIENTS_PARITY.md §4.3.1`）**：
  - `GET /api/v1/discover`（免登录最小脱敏，仅返回 `{ service: "AVera", server_id, server_name, version, port, sandbox_mode, setup_required }` 及显式 `advertise_url` / 管理员勾选共享时的 `wan_url`；关闭发现时返回 `404`）；
  - `UDP 8781` 广播应答（接受纯文本 `AVERA_DISCOVER_V1` 或 `{"magic":"AVERA_DISCOVER_V1","nonce":"..."}`）+ 标准 mDNS `_avera._tcp.local.`；
  - `GET/PUT /api/v1/network/discovery`（管理员热配置 `enabled`/`server_name`/`advertise_url`/`wan_url`/`share_wan_url` 并免重启生效）。
- **旧版搬家免手填与影片路径自动接通**：`GET /api/v1/migration/auto-detect`（自动探测旧库与外部资源目录）、`POST /api/v1/migration/dry-run`（同步抽检旧版各媒体库样本影片并自动发现新挂载路径返回 `media_path_summary`/`auto_path_mappings`）、`POST /api/v1/migration/verify-media-path`（向导内即时抽检用户手填目录并纠偏父目录）、`POST /api/v1/migration/{run,incremental}`（支持携带 `path_mappings` 搬家前自动落盘并立即可播），以及搬家后一键接通 `POST /api/v1/path-mappings/auto-detect`。
- **Emby 级多用户管理、分库授权与能力开关（`DESIGN_CLIENTS_PARITY.md §4.2.1`）**：
  - 管理员专属：`GET/POST /api/v1/users`、`GET/PATCH/DELETE /api/v1/users/{id}`、`POST /api/v1/users/{id}/reset-password`、`POST /api/v1/users/{id}/disable`（停用即刻吊销该用户全部在线会话/令牌）、`GET /api/v1/admin/sessions`（全服活跃设备，复用 `DELETE /api/v1/auth/sessions/{session_ref}` 踢下线）、`GET/PUT /api/v1/admin/auth-settings`（`hide_users_on_wan`/`hide_all_public_users`/`session_limit_policy`），强制禁止删除/停用/降级最后一位有效管理员（`409`）；
  - 用户自助与免登录选人：`PUT /api/v1/users/me/profile`、`POST /api/v1/users/me/password`、`GET /api/v1/auth/me`（含角色、头像、显示名与全量能力开关）、`GET /api/v1/auth/public-users`（仅返回未停用且未隐藏用户最小 4 字段，外网默认自动隐藏，零泄露）；
  - 服务端硬执行：`allowed_library_ids` 统一硬过滤片库/列表/首页/横幅/推荐/搜索/刷一刷/详情/播片/下载/缩略图/字幕（越权返 `403`）；`can_download` 拦截 `GET /api/v1/media/download/{source_id}` 与 `?download=1`（`403`）；`can_use_ai` & `ai_daily_budget_usd` 拦截消费型 AI 任务（`403`/`429`）；`can_cast` 拦截投屏链接/口令（`403`）；`can_edit_meta` 放行授权库内手改元数据与封面；`max_concurrent_sessions` 自动按策略踢出最早会话（带显式提示）或拒绝新登录（`429`）。

## 4. 旧版过渡兼容层（`/api/user/*`）
- 覆盖 `amane-hap` 133+ 公开端点（含免登录 `GET /api/user/ping`、`?ct=` 只读投屏、`suggest()` 真实 `actors.id`/`gender`/`image`/`alias`、`libraries[].count`、`image_token: ""`、`reason_kind`、按库分栏 `rows`、`shorts` 秒级 `start`/`dur`、`/trailer/{id}` & `/trailers` 及 AI 薄转发）。
