# AVera 模块地图与影片页登记表（活索引）

> 归属：开发角色按增量维护（仅更新受影响行，严禁整篇重写）。

## 1. 核心模块地图

| 路径 | 职责 |
|---|---|
| `packages/design-tokens/tokens.json` | 唯一视觉真相源（8 套宝石色 + `#0B0B0F` + 四层 `EdgeLight`） |
| `packages/design-tokens/assets/` | 原版 `1024×1024` 3D 蔷薇丝带 `A` 品牌图标（深底与透明前景双版本，五端共享） |
| `packages/design-tokens/generated/` | 自动生成的 `tokens.css` / `ThemeTokens.ets` / `avera_tokens.dart` |
| `packages/api-schema/` | `openapi-v1.json`、`golden/compat_golden.json`、`schemas/plugin-manifest.schema.json` |
| `server/config.py` | 冷热目录解耦、冻结常量、`PathMapper`、四通道 `ProxyRouter`、密钥掩码 |
| `server/context.py` | `AppContext` 装配与派生资源 `?v=N` 签名生成 |
| `server/auth.py` | Session Cookie + CSRF/Origin、禁 `?token=`、IP 5 错 429 锁定、RBAC、设备会话吊销 |
| `server/db/schema.py` & `connection.py` | 物理双库 `catalog.db` / `user.db`（WAL + `busy_timeout=10000`）、全用户表 `user_id=1`、升级前快照自动回滚 |
| `server/db/canonical.py` & `text_norm.py` | `canonical_key` / 多版本 / 分片解析、四字典 CJK 归一与 `avera_rel` |
| `server/db/backup.py` | SQLite 在线热备、三类快照留存上限清理、`canonical_key` 可携带导入/回滚 |
| `server/db/migrate_v3.py` | 旧版 Amane 三步无痛迁移引擎（Dry-Run / 全量 30+ 表 / 增量追平） |
| `server/providers/fs_probe.py` | FUSE/SMB 断挂精判（仅 `ENOENT` 标离线，`ENOTCONN`/`EIO` 保护库存不动） |
| `server/providers/base.py` | `upsert_catalog_item`（`locked_fields` 保护）、统一 `compute_marks()` 唯一源 |
| `server/providers/{local_dir,emby_jellyfin,legacy_amane}.py` | 三类只读媒体源 Provider（含 `.strm` 零探测与冷盘幽灵保留） |
| `server/media/{signing,thumbs,streaming,housekeeping}.py` | HMAC 签名、三级 WebP `?v=1` + `ETag/304` + LRU、Direct Play (`206`) & Web Remux、空间保洁 |
| `server/api/v1/router.py` & `server/compat/router.py` | `/api/v1/*` 冻结主接口与 `/api/user/*` 旧客户端兼容层 |
| `server/api/v1/m2_router.py` | M2 刮削、热更规则、前后缀自学习、收件箱、LLM 补译、预告片代理与洗版回收站接口 |
| `server/scraper/{engine,adapters,normalizer,cropper,rule_packs,affix_learner,circuit_breaker,field_registry,triage,translator,trailers,quality}.py` | M2 自研抗脆弱三级刮削、六道治理、异常分诊四元组、人脸感知裁图与智能洗版 |
| `server/ai/llm_core.py` | 统一 LLM 底座（7 道防烧钱硬保险丝、双池预算、时间窗、透明计价账本） |
| `server/app.py` | FastAPI 工厂入口 + 静态 Web 控制台托管 |
| `apps/web/{index.html,styles.css,app.js}` | 暗夜玻璃 Web 迁移向导与沙盒控制台（含公共 `renderMarkBadges` / `renderFilmCard`） |
| `tools/` | `gen_tokens.py`、`check_secrets.py`、`check_version.py`、`check_frozen.py`、`parallel_lock.py`、`device_gate.py`、`regress_api.py`、`cleanup_local.py`、`smoke_sandbox.py` |

## 2. 已登记影片渲染页面清单（`DESIGN_UI_RULES.md §2.6`）

| 端 | 页面 / 模块 | 位置 | 公共组件 | 状态 |
|---|---|---|---|---|
| Web | 控制台片库页 | `apps/web/app.js` (`#tab-libraries`) | `renderFilmCard` + `renderMarkBadges` | M1 已对齐（消费服务端 `marks`） |
