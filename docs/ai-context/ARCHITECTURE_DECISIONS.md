# AVera 关键架构决策记录（ADR · 活索引）

| 编号 | 决策 | 背景与理由 |
|---|---|---|
| **ADR-001** | 物理双库 `catalog.db` + `user.db`（WAL + `busy_timeout=10000`），用户表全量预留 `user_id DEFAULT 1` | 后台大扫描不阻塞观影；跨源绑定 `canonical_key` 永不丢多年观影记忆；未来多账号零重写演进 |
| **ADR-002** | `server/app.py` 仅暴露 `create_app()` 工厂，不做模块顶层实例化 | 防止 `import server.app` 时在仓库根目录误生成 `.avera-data/` 运行态目录 |
| **ADR-003** | 媒体缺失判定强制使用 `server/providers/fs_probe.py` 显式区分 `ENOENT` 与 `ENOTCONN`/`EIO` | 防止 CloudDrive2/Rclone/SMB 瞬时断挂被 `exists()` 误判为文件消失而污染库存 |
| **ADR-004** | 派生缩略图强制绑定 `THUMB_ASSET_VERSION`（`?v=1` + 文件名前缀 `v1_`），备份/快照全量纳入留存清理 | 满足 `AGENTS.md §4.5`：算法升级即刻失效旧缓存，长期无人值守绝不撑爆磁盘 |
| **ADR-005** | 服务端 `compute_marks()` 为全端唯一标记真相源 | 满足 `DESIGN_UI_RULES.md §2.2`，杜绝各端逐页拼接标记导致漏标或顺序不一 |
| **ADR-006** | 跨 worktree 资源锁存放于 `git rev-parse --git-common-dir`/parallel-locks | 无论检出多少工作树均共享唯一原子 `os.mkdir` 锁与随机持有凭据 `token` |
