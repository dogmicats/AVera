# 双版本弹幕迁移与多入口切源一致性任务登记

- **登记时间**：2026-12-14 15:06（香港）
- **起点提交**：`94d047d`（体验保护基线 `83c6336`）
- **发起与整合端**：Antigravity（前端主责：页面、多入口跳转、切源竞态与版本展示）
- **后端主责端**：Codex（数据模型、迁移幂等、来源身份溯源与接口版本校验）

## 1. 问题与反例（第一性原理复核）
1. **搬家吞记录（2 → 1）**：`server/db/migrate_v3.py:1603–1623` 以 `(canonical_key, t_ms, body)` 判重，遗漏 `file_key` 与来源记录身份；同片双版本同秒同文弹幕全量迁移即由 2 条变 1 条，反复增量仍为 1 条。
2. **前后端字段错配导致 Web 写入失败/时间异常**：`apps/web/src/api/client.ts:500` 发送 `{ time_sec, text, file_key }`，而 `server/compat/m35_compat.py:1437` 读取 `body` 与 `t`；读接口 `list_annotations` 返回 `t_ms`/`body` 并在指定 `file_key` 时省略 `file_key`。
3. **多入口与切源版本串位**：
   - `DetailPage.tsx:1424` 跳转播放缺少 `&key=`，点版本 B 的弹幕会落入默认版本；
   - `PlayerPage.tsx:157,158,1306` 读写弹幕均使用初始 URL `fileKey` 而非当前生效版本（`effectiveKey` / `primarySource`），切源后读写不跟随当前版本，且缺少请求代次与版本校验，旧请求晚到可能覆盖当前版本视图。
4. **旧数据无版本标识归属**：老库无 `file_key` 或无法唯一映射的记录，禁止静默归并到第一版，须保留原记录并明确标记「未分版本/历史待确认」。

## 2. 写入边界与冻结声明
- **前端可写（Antigravity 主责）**：`apps/web/src/api/client.ts`、`apps/web/src/types/amane.ts`、`apps/web/src/pages/DetailPage.tsx`、`apps/web/src/pages/MinePage.tsx`、`apps/web/src/pages/PlayerPage.tsx`（**严禁修改播放器内核参数 `mpvLoad` / `hwdec` / `vo` / remux 探测与玻璃播控逻辑**）。
- **后端可写（Codex 主责，须由后端主责方实作后经发起端审查整合）**：`server/db/schema.py`、`server/db/connection.py`、`server/db/migrate_v3.py`、`server/domains/media_experience.py`、`server/compat/m35_compat.py`、后端专项回归测试。
- **公共文档（仅发起端整合写入）**：本登记、`docs/ai-context/CURRENT_STATE.md`、`AGENTS.md` / `docs/DESIGN_PRODUCT_VISION.md`（按用户指令补强第一性原理条款）、`CHANGELOG.md`、`CHANGELOG.user.md`。

## 3. 验收标准（对应 `DESIGN_PRODUCT_ACCEPTANCE.md`「搬家后找回那一幕」）
- 同片双版本同秒同文各 1 条弹幕：全量迁移 + 连续 2 次增量 + 中断重试后，仍为各 1 条且归属正确版本（绝不 2 → 1、绝不重复膨胀）；
- 老数据无版本标识或歧义版本：保留原记录、可追溯、绝不静默并入第一版；
- 服务端校验写入/查询的 `file_key` 归属目标影片（拒绝串片冲突），且始终返回规范版本标识与可读版本标签；
- 前端从详情、我的、历史、续播进入播放页并快速切换版本（含模拟旧请求晚到竞态），读列表与新增弹幕严格绑定目标版本，退出重进后版本与弹幕完全一致。

## 4. 独立评审回执与共识（2026-12-14 15:07）
- **Codex 独立评审回执（`review.py --to codex`）**：
  1. 规范补强「第一性原理」妥当，已按建议明确其作为判断方法须服从既有体验保护、授权与兼容性约束，并已写入 `AGENTS.md` §0 与 `docs/DESIGN_PRODUCT_VISION.md`。
  2. 弹幕方案按四项条件采纳落地：
     - **版本键与可审计映射**：迁移时仅在旧库 `files` 与新 `catalog_sources` 存在唯一可证实匹配时映射为 `f{new_source_id}`，同时在 `legacy_file_key` 保留原值可审计；无唯一匹配或空值保持原样（不静默改写或落入首版），并在查询时动态标记 `version_status`（`matched` / `unassigned` / `unmatched`）。
     - **来源记录幂等**：`source_uid` 包含来源库身份与旧表稳定行标识（`id` 或 `rowid`），加局部唯一索引并在事务内 `INSERT OR IGNORE`，确保同秒同文多条真实记录不被误合，全量/反复增量/中断重试严格不增不漏且对账准确。
     - **接口兼容与防冲突**：写接口兼容 `body`/`text` 与 `t_ms`/`t`/`time_sec`（同时传入且冲突时 400 拒绝），校验非空 `file_key` 归属目标影片（拒绝串片与未知孤儿键写入），读接口始终返回 `file_key`、`legacy_file_key`、`file_label`、`version_status` 与隔离的 `unassigned_items`，并支持显式人工归属接口。
     - **切源防竞态**：前端按 `AbortSignal` + 请求代次 + 版本双重校验丢弃晚到响应，新增绑定发起时快照版本，不碰播放内核。

## 5. 2026-12-14 15:21（香港）接手后端

- 功能归属：用户转由 Codex 接手双版本弹幕后端。Neon 额度已用完，前端改动保留，不代签复核。
- 当前任务：先核对旧 Amane、全量和增量、恢复备份、接口读写与归属，补充真实 HTTP 测试。保留原入口与未分版本老记录。
- 写入路径：沿用 §2 后端及交接台账范围，专项为 `tests/test_dual_version_danmaku.py`。补充 `server/db/backup.py`（导出恢复仍按秒和正文合并）、`server/api/v1/m35_router.py`、`server/api/v1/router.py`（同一弹幕的标准入口与详情）、`packages/api-schema/openapi-v1.json`（仅同步本批差异）。
- 公共件：同一版本内修复，保持兼容，核验新旧数据。测试证据保存在本机忽略目录。
- 并发：Antigravity 已启动的 Codex CLI 暂持迁移、领域、兼容路由三处写入，确认结束后才在此基础上整合。其余未提交改动均保留。不操作正式库与客户数据。

## 6. 2026-12-14 15:30（香港）本轮通过，用户豁免剩余验收

弹幕定位为基础能力。按用户决定，后端在此收口，不继续消耗开发与验收资源。本决定只用于本批弹幕，不改变其他功能的交付标准。此前的 CLI 写入已结束，Codex 已接手并整合后端，前端工作区保留原状。

- 已有证据：隔离测试里，旧库中断后续传、两次增量、同片双版本及同版本同文、旧编号与新编号碰撞、缺失版本、手动归属、导出再恢复、旧库升级均跑过。5 条保留 5 条，手动确认后两版分别 1 和 3 条，另有 1 条未分版本。已核对原 Amane 按文件分组的行为。
- 限制：本次迁移以同一旧库路径和稳定行标识识别来源。移动旧库路径、跨机重编号未验证。正式 Web 切源、实际网络联调、真机真库、Neon 独立复核均未作为本轮通过依据。额度恢复后无需自动重开。
- 下一项为追更误判。未动正式库，未发布。释放本批后端公共件。
