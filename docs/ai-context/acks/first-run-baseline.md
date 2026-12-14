# 新盘首次使用 · 基线与恢复演练

1. 用户要求先在可回退环境体验新装，按前十分钟契约取证。开发整合角色 Codex，起点 7b0e60a。
2. 核对 NAS 和已有实例，隔离空库、验证撤除或恢复，实测正式 Web 操作和服务端路径。无安全回退时先本机验证。
3. 登记 docs/ai-context/acks/first-run-baseline.md、交接 docs/ai-context/CURRENT_STATE.md，测试辅助和脱敏结果在本机忽略目录 .avera-local/first-run/。业务整改若有另登记。
4. 占用 sandbox-8780 独占锁。不动共享运行实例、正式端口、前端修改、私人配置或播放内核。
5. 其他工作区有未提交改动。以已提交源码作为可重现对照，禁止提交无关文件。交付前请 Neon 独立复核场景。

## 从基线转入首批整改（7b0e60a）

1. 真实新装从“管理片源”添加本地文件夹后首屏空等。只修这条路径及共用的目录遍历保护。
2. Codex 后端按请求仅提前启动新增本地库，保护定时和手动扫描免重复，边遍历边入库，区分无权读取。Neon 正式 Web 面向首次添加与空白片库提供及时反馈。联调在隔离副本。
3. 后端 server/api/v1/router.py、server/ingest/pipeline.py、server/providers/local_dir.py、tests/test_first_run_local.py。前端 apps/web/src/api/averaV1.ts、apps/web/src/components/admin/CategorySourceConfigPanel.tsx、apps/web/src/pages/LibraryPage.tsx。整合按需更新 CHANGELOG.md、CHANGELOG.user.md 和本登记及交接。
4. 接口为可选 initial_scan，旧调用不变。共享扫描、权限和查询缓存需保留兼容。其他页面和播放内核不动。
5. 已撤除 NAS 隔离副本，未再启动重负载。Neon 仅独立净副本，Codex 审核后整合。其他未提交工作不动。

## 用户追加要求 · 落实已确定体验

1. 当前批次继续推进可见内容优先、无模型、收藏续播及追更恢复。保护此前用户手感，弹幕免验不外推。
2. Codex 扩充服务端优先级和模型可用状态，核实追更数据。Neon 独立处理 Web 空态、可见性信号和相关入口。
3. 除上方登记外，后端 server/ai/llm_core.py、server/ai/subtitles.py、server/ai/search_and_curate.py、server/api/v1/m3_router.py、server/compat/m35_compat.py，测试 tests/test_first_run_local.py、tests/test_first_run_radar.py。Web apps/web/src/pages/HomePage.tsx、DetailPage.tsx、StoryModePage.tsx、PlayerPage.tsx、RadarPage.tsx，apps/web/src/components/admin/BatchAiBackfillPanels.tsx、apps/web/src/components/overlays/GlobalOverlays.tsx、apps/web/src/components/media/PosterCard.tsx，apps/web/src/api/firstRun.ts。
4. 不发送用户媒体、私密配置、截图给 CLI。公共接口只增量，既有入口按任务可用状态判断。
5. DetailPage 与 PlayerPage 存在既有改动，隔离保留并只合并增量。旧迁移和其他客户端保留对照，未实际验证的范围不判通过。
追加共用定时通知 server/caretaker/service.py，沿用相同的巡检结论。
回归发现同一待审项重复计为新推送，登记 server/ingest/pool.py，仅修复同渠道重复计数。
追加 server/compat/router.py、server/domains/discovery.py，详情、首页和章节墙同步按真实已有小说判断。
登记 server/ai/vision.py、server/context.py，处理可见优先和实际复现的空检查覆盖上一轮视觉补齐进度。
新增 apps/web/src/types/amane.ts 的可选本地文件提示类型，仅管理员在无封面的本地卡片可见，未触碰原有未提交字段。
补充 server/media/vhash.py，只限制后台指纹取帧的过滤与 PNG 编码线程，保持解码与取样算法不变。

## 2026-12-14 16:57 香港 · 本地 Web 与后端阶段记录

- 复现。基线 Chrome 管理片源 → 添加文件夹 → 片库，30 秒空，56.44 秒数据库出现首条，68.8 秒页面仍无卡。原因是新增等待定时器、全树收集且客户端空库不跟进。server/providers/local_dir.py:544、server/ingest/pipeline.py:1495、apps/web/src/pages/LibraryPage.tsx:601 现在从新建物理目录按需启动，边枚举边发布，首批位置保持稳定。关闭自动扫描、云端和旧调用保留原流程。失败保留既有记录。
- 实测。独立干净副本，Chrome 1440×960，空库、无模型，2 层合成盘中两份同名异片和一份副本。人为阻塞下一目录，0.36 秒出现首卡，放行后 2.19 秒出现第二部，第一张 ID、坐标未变，3 源 2 部。4.73 秒浏览器已解码并播放。收藏、播放约 18 秒、关页、重开收藏从 14 秒继续。播放器原有 15 秒周期保存，关页可能损失几秒，未改内核。旧小说链接有原片、详情和配置出路。空目录、模拟拒绝整个目录和局部目录、36 条快速滚动均走过真实页面。局部不可读时可读的一条仍可点开。
- server/ingest/pipeline.py:562、server/ai/vision.py:2160、apps/web/src/api/firstRun.ts:210。按详情和播放、可见、邻近、普通分层。滚动 12 次最终一次上报 11 张可见和 5 张邻近，离屏撤回，过期 30 秒。连续提权四次保留一次普通机会。播放时首次发现、后台处理、视觉批次在读盘间隙让出 250 毫秒。实测播放状态开启让行，暂停清除。没有抢占已在运行的单次操作。
- server/ai/llm_core.py:212、server/api/v1/router.py:861。按任务配置、权限、暂停和额度分别判断，已生成小说与普通章节单独识别。无模型详情没有小说生成与翻译。免密本地模型、分任务、缓存和额度由服务端回归覆盖。未作所有账号、所有端和所有定时任务零调用的穷举证明。
- 真实 NAS。独立内网、无默认路由、媒体只读、空数据卷，使用新库但不能保证操作系统盘缓存冷。早期手动扫描和两轮全量试跑先后遇主机负载或进程阈值主动撤回，不能将主机负载归因于单一进程。限制指纹过滤与编码线程后，在低优先级和资源约束下完整发现。按首次添加、模型状态、列表、详情、分段读取、焦点、收藏、历史、重登、重读对账共十项 HTTP PASS 10 / FAIL 0。0.759 秒首条接口，1.121 秒经播放地址解码首帧，30 秒 97 条，139.387 秒结束发现，498 源 481 条。重登核对收藏、写入的 38 秒和来源仍在。不是 NAS 浏览器计时或全量后处理完成时间。各轮撤除临时容器与网络，原实例身份、挂载和重启计数未变。NAS 之后加的邻近、播放让行与局部目录提醒只在本机复核。
- server/ai/search_and_curate.py:2046、server/ingest/pool.py:525。巡检失败保留上次成功时间，来源恢复后按实际新增计数。注入中断后补回 15 条，复查 0，取消期间不投递。公开样本首选 403，备用页独立解析 40 条与程序相符，30 折叠、10 待审，再查 0。补充资料有一次 429。不能外推为长期无漏报、所有渠道可用或独立于该页的完整发布清单。
- Neon 经本机订阅 CLI 在隔离副本提交前端补丁并独立评审，提示位置跳动、空态、限流、回退进度、外站样本等风险，只认可局部收口。Codex 整合补齐相邻卡、播放让行和部分目录失败后完成复测。NAS 主机限额仅用于试验，未改正式配置。证据仅存本机 .avera-local/first-run/ 下的 web.log、final-check.log、last-*.png、empty/denied/partial/scroll 的日志与截图、idle.log、compare.log、suite-final.log、final-peer.txt。弹幕按用户决定未另测。多端、旧库长时、长期外站覆盖与全量后处理仍待核。
