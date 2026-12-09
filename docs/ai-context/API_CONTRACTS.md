# AVera 核心接口契约速查（活索引）

> 权威机器定义：`packages/api-schema/openapi-v1.json`（51 条路径）；Golden 回归基准：`packages/api-schema/golden/compat_golden.json`。

## 1. 认证与安全基线
- 认证方式：Web 走 `HttpOnly + SameSite=Strict` Cookie（`avera_session`）+ 变更请求必带 `X-AVera-CSRF`；原生端/CLI 走 `Authorization: Bearer <token>`。
- **永久禁用**：任何请求携带 `?token=` 一律返回 `401`。
- 限流：同 IP 连续 5 次登录失败返回 `429` + `Retry-After: 900`。

## 2. 影片列表与详情统一字段契约（`DESIGN_UI_RULES.md §2`）
- `GET /api/v1/catalog/items` 与 `GET /api/v1/catalog/items/{canonical_key}`：
  - 统一由服务端 `compute_marks()` 输出 `marks: list[str]`（固定顺序 `无码 > 破解 > 流出 > 中字 > 4K`）；
  - 列表项必含：`id`、`canonical_key`、`number`、`title`、`score`、`marks`、`is_online`、`has_poster`、`history`、`locked_fields`、`urls`；
  - `trailers` 在 `AVERA_TRAILERS_ENABLED=0`（默认）时强制返回 `[]`。
- 派生缩略图：`GET /api/v1/media/thumb/{item_id}?tier=thumb_sm|thumb_md|orig&v=1&exp=...&sig=...`（响应带强 `ETag` 与 `X-AVera-Asset-Version: 1`）。
- 播放：`GET/HEAD /api/v1/media/play/{source_id}?mode=direct|remux&start=0&exp=...&sig=...`。

## 3. 旧版过渡兼容层（`/api/user/*`）
- 已打通：`config`、`libraries`、`home`、`browse`、`item/{id}`、`favorites`、`favorites/ids`、`history`、`backup/{export,import,rollback-info,rollback}`、`taste`。
- 所有整数 `item_id` 自动映射 `catalog_items.id` / `legacy_metadata_id` → `canonical_key`。
