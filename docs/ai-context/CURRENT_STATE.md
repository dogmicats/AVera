# AVera 当前研发态与交接摘要（活索引）

- **当前批次版本**：`0.3.5-m3.5.1`（M0–M3.5 全量代码审计整改封板 + 新片入库全自动飞轮 `§1.5` 全线打通）
- **当前运行沙盒**：本机 `http://127.0.0.1:8780`（数据隔离在 `.avera-sandbox/`，全量列入 `.gitignore`）
- **最近交接摘要（≤5 条）**：
  1. **2026-12-09 22:24**：在 `main` 补通 `DESIGN_CARETAKER_ECOSYSTEM.md §1.5` **新片入库全自动飞轮（Auto-Ingest Flywheel）**，提交 `7e67eab`。
  2. **2026-12-09 22:31**：在 `main` 补通订阅池分池 `auto_push`/批量 `batch-decide`、`PluginHostAPI` 4 项原子能力与 MCP 4 项自然语言造插件工具，提交 `60d66bf`。
  3. **2026-12-09 22:46**：在 `main` 完成 `DESIGN_CLIENTS_PARITY.md §4.3.1` **Emby 级零配置局域网自动发现**，提交 `ee7e911`。
  4. **2026-12-09 23:21**：修复真实 NAS Docker 部署 4 项问题（`Dockerfile` flat-layout、`:ro` WAL `user.db` 安全快照、独立 `amane-resources` 挂载迁移、自动识别折叠路径），提交 `d79cfa1`/`df242df`。
  5. **2026-12-10 08:57**：在 `main` 落地 `DESIGN_CLIENTS_PARITY.md §4.2.1` **Emby 级多用户管理、分库授权与细粒度能力开关**（`user.db` v6 安全增量升级、完整管理员与自助用户接口、免登录选人外网隐藏防泄露、全链路服务端分库硬过滤与五大能力开关拦截、`openapi-v1.json` 同步 440 paths）。
- **已知注意事项**：
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`（已加 6 位 `#RRGGBB` 强校验）；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - **下一步**：`main` 契约与规范已封板就绪，可正式切出并行 `git worktree` 启动 **M4（五端全平台齐步拉齐）**。
