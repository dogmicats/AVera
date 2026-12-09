# AVera 当前研发态与交接摘要（活索引）

- **当前批次版本**：`0.3.5-m3.5.1`（M0–M3.5 全量代码审计整改封板 + 新片入库全自动飞轮 `§1.5` 全线打通）
- **当前运行沙盒**：本机 `http://127.0.0.1:8780`（数据隔离在 `.avera-sandbox/`，全量列入 `.gitignore`）
- **最近交接摘要（≤5 条）**：
  1. **2026-12-09 19:56**：完成 M3.5a/b/c 全量融合收口与 `amane-hap` 133 端点全兼容，提交 `f61c7f1`。
  2. **2026-12-09 21:48**：完成 **`M3.5.1`（`0.3.5-m3.5.1`）全量审计整改封板**（9 P0 + 11 P1 + 4 P2 + 3 项封板收尾），提交 `2e4351b` 与 `a8c313f`。
  3. **2026-12-09 22:24**：在 `main` 补通 `DESIGN_CARETAKER_ECOSYSTEM.md §1.5` **新片入库全自动飞轮（Auto-Ingest Flywheel）**，提交 `7e67eab`。
  4. **2026-12-09 22:31**：在 `main` 补通订阅池分池 `auto_push`/批量 `batch-decide`、`PluginHostAPI` 4 项原子能力与 MCP 4 项自然语言造插件工具，提交 `60d66bf`。
  5. **2026-12-09 22:44**：在 `main` 完成 `DESIGN_CLIENTS_PARITY.md §4.3.1` **Emby 级零配置局域网自动发现**（`server/network/discovery.py` 永久 `server_id` + `UDP 8781` + 标准 mDNS `_avera._tcp.local.` + 免登录最小脱敏 `/api/v1/discover` + 管理员热配置 `/api/v1/network/discovery` + Docker `8781/udp` 映射），新增 `tests/test_lan_discovery.py` 并重导 `openapi-v1.json`（零改动 `apps/*`）。
- **已知注意事项**：
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`（已加 6 位 `#RRGGBB` 强校验）；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - **下一步**：`main` 契约与规范已封板就绪，可正式切出并行 `git worktree` 启动 **M4（五端全平台齐步拉齐）**。
