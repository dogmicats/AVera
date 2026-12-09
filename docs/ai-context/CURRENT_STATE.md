# AVera 当前研发态与交接摘要（活索引）

- **当前批次版本**：`0.3.0-m3`（M0 + M1 + M2 已验收并提交 `78e633d`，M3 全场景 AI 体验、本地文件规范整理、自治管家与开放生态已完成待验收）
- **当前运行沙盒**：本机 `http://127.0.0.1:8780`（数据隔离在 `.avera-sandbox/`，全量列入 `.gitignore`）
- **最近交接摘要（≤5 条）**：
  1. **2026-12-09 17:02**：完成 Web 四页真实场景引导重构与原版 `1024×1024` 3D 蔷薇丝带 Logo，M0+M1 获用户验收通过。
  2. **2026-12-09 18:02**：完成 M2 17 路多源扩容、23 样本外网实刮、YuNet v3 真人脸裁图与红队收口，提交干净本地 commit `78e633d`。
  3. **2026-12-09 18:59**：完成 M3 全量交付、红队 P0/P1 收口与网盘挂载/播片全链路防风控（`is_cloud_mount` + 4 MiB `CloudBlockCache`），提交 `30bc134` 与 `55cb501`。
  4. **2026-12-09 19:25**：完成 M3.5 前全仓 18 项深度审计清零（P0 安全/LLM 字幕签名/`-C` 误判/Dockerfile/真每日推荐与全库去截断/128KB 盲盒配对；P1 精确 CSRF+MCP Cookie/15 项全量便携备份与非破坏回滚/远程 Emby 封面与流回放/后台周期调度与每日自动热备/ASS 动态解列/全热路径 `probe_path`+`scandir` 缓存/`PRAGMA quick_check`；P2 评论去重/译后刷 FTS/清理旧演员/兼容层 `marks`+真每日推荐+`client_ts`/MCP 详情补全与番号归一化），新增 `tests/test_m3_audit_18_fixes.py`（全仓 53 项单测 + `:8780` 实测全绿）。
- **已知注意事项**：
  - **M3.5 融合衔接铁律（审计 #18）**：进入 M3.5 时，旧仓在线字幕工作台直接融进 `server/ai/subtitles.py`，演员主动巡检直接融进 `server/ai/search_and_curate.py`，严禁并存两套平行逻辑；
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - 下一步进入 **M3.5（旧仓验证功能无损融合收口）** → **M4（五端全平台齐步拉齐）**。
