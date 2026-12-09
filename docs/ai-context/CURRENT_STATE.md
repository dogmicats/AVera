# AVera 当前研发态与交接摘要（活索引）

- **当前批次版本**：`0.3.5-m3.5`（M0–M3 + 18 项全仓深度审计已提交 `6aa5ca4`；M3.5a/b/c 旧仓验证功能无损融合与 `amane-hap` 133 端点全兼容已完成待验收）
- **当前运行沙盒**：本机 `http://127.0.0.1:8780`（数据隔离在 `.avera-sandbox/`，全量列入 `.gitignore`）
- **最近交接摘要（≤5 条）**：
  1. **2026-12-09 18:02**：完成 M2 17 路多源扩容、23 样本外网实刮、YuNet v3 真人脸裁图与红队收口，提交 `78e633d`。
  2. **2026-12-09 18:59**：完成 M3 全量交付、红队 P0/P1 收口与网盘挂载/播片全链路防风控（`is_cloud_mount` + 4 MiB `CloudBlockCache`），提交 `30bc134` 与 `55cb501`。
  3. **2026-12-09 19:25**：完成 M3.5 前全仓 18 项深度审计清零并补齐回归测试 `tests/test_m3_audit_18_fixes.py`，提交 `6aa5ca4`。
  4. **2026-12-09 19:56**：完成 **M3.5a/b/c 全量融合收口**——`user.db` v3 自动升级与预备份、`server/domains/` 统一跨库查询/分面/演员/合集/亮点/批注/剧照/封面/签名流/搜索智能/14 报表统计/天梯榜/存储治理/投屏/云端偏好与移动端扫码登录；在线字幕工作台（默认开启 `xunlei`+`javzimu`）直接融进 `server/ai/subtitles.py`；演员主动巡检融进 `server/ai/search_and_curate.py` + `CaretakerService` 夜间调度；`/api/v1/*` + `/api/user/*` 133 项 `amane-hap` 公开端点零缺口（含免登录 `/api/user/ping`、`?ct=` 只读投屏认证与双 ID 防冲突修复）。
- **已知注意事项**：
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - 下一步进入 **M4（五端全平台齐步拉齐：HarmonyOS 升级 + Desktop/Web + Android/iOS Flutter 1:1 对齐）**。
