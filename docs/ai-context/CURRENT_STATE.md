# AVera 当前研发态与交接摘要（活索引）

- **当前批次版本**：`0.3.5-m3.5.1`（M0–M3.5 全量代码审计整改与 M4 契约封板完成，9 项 P0 + 11 项 P1 + 4 项 P2 全部清零）
- **当前运行沙盒**：本机 `http://127.0.0.1:8780`（数据隔离在 `.avera-sandbox/`，全量列入 `.gitignore`）
- **最近交接摘要（≤5 条）**：
  1. **2026-12-09 18:59**：完成 M3 全量交付、红队 P0/P1 收口与网盘挂载/播片全链路防风控（`is_cloud_mount` + 4 MiB `CloudBlockCache`），提交 `30bc134` 与 `55cb501`。
  2. **2026-12-09 19:25**：完成 M3.5 前全仓 18 项深度审计清零并补齐回归测试 `tests/test_m3_audit_18_fixes.py`，提交 `6aa5ca4`。
  3. **2026-12-09 19:56**：完成 M3.5a/b/c 全量融合收口与 `amane-hap` 133 端点全兼容，提交 `f61c7f1`。
  4. **2026-12-09 20:49**：总策划/审计完成 M0–M3.5 全量代码审计，输出 `docs/AUDIT_M0_M35_REMEDIATION.md`（9 P0 + 11 P1 + 4 P2）。
  5. **2026-12-09 21:48**：完成 **`M3.5.1`（`0.3.5-m3.5.1`）全量审计整改封板**——9 项 P0、11 项 P1 与 4 项 P2 及 3 项封板收尾补修（`vision.py` `index_item_stills`/`unpack_embedding`/去 `LIMIT 300`、`compose.standalone.yml` `AVERA_PLUGINS_DIR`+可选 Watchtower、归档 `docs/archive/AUDIT_M0_M35_REMEDIATION.md`）全部闭环，最新规范总纲与代码基线已统一入库 `main`，可随时切出 `git worktree` 启动 M4。
- **已知注意事项**：
  - 任何修改 `packages/design-tokens/tokens.json` 后必须跑 `python tools/gen_tokens.py`（已加 6 位 `#RRGGBB` 强校验）；
  - 碰真机/模拟器前必须先跑 `python tools/device_gate.py`（当前默认 `DENIED`）；
  - **下一步**：`main` 契约与规范已封板就绪，可正式切出并行 `git worktree` 启动 **M4（五端全平台齐步拉齐）**。
