# AVera 当前研发态与交接摘要（活索引）

- **当前批次版本**：`0.3.5-m3.5.1`（M0–M3.5 全量代码审计整改封板 + 新片入库全自动飞轮 `§1.5` 全线打通）
- **当前运行沙盒**：本机 `http://127.0.0.1:8780`（数据隔离在 `.avera-sandbox/`，全量列入 `.gitignore`）
- **最近交接摘要（≤5 条）**：
  1. **2026-12-09 19:25**：完成 M3.5 前全仓 18 项深度审计清零并补齐回归测试 `tests/test_m3_audit_18_fixes.py`，提交 `6aa5ca4`。
  2. **2026-12-09 19:56**：完成 M3.5a/b/c 全量融合收口与 `amane-hap` 133 端点全兼容，提交 `f61c7f1`。
  3. **2026-12-09 21:48**：完成 **`M3.5.1`（`0.3.5-m3.5.1`）全量审计整改封板**（9 P0 + 11 P1 + 4 P2 + 3 项封板收尾），提交 `2e4351b` 与 `a8c313f`。
  4. **2026-12-09 22:24**：在 `main` 补通 `DESIGN_CARETAKER_ECOSYSTEM.md §1.5` **新片入库全自动飞轮（Auto-Ingest Flywheel）**，提交 `7e67eab`。
  5. **2026-12-09 22:29**：在 `main` 补通 `DESIGN_CARETAKER_ECOSYSTEM.md §2.1/§2.2/§5.2/§6.2`——**订阅池分池 `auto_push`/批量 `batch-decide`（`user.db` v5 强制快照升级）、增强 `PluginHostAPI` 4 大原子能力 + 插件定时任务直挂管家、MCP 新增 4 项自然语言插件共创工具**（受 `AVERA_MCP_ALLOW_PLUGIN_WRITE=1` 默认关闭保护），新增集成测试 `tests/test_pool_channels_and_mcp_plugins.py` 并重导 `packages/api-schema/openapi-v1.json`（零改动 `apps/*`）。
- **已知注意事项**：
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`（已加 6 位 `#RRGGBB` 强校验）；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - **下一步**：`main` 契约与规范已封板就绪，可正式切出并行 `git worktree` 启动 **M4（五端全平台齐步拉齐）**。
