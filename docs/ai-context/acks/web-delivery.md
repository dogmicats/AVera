# 后端与正式 Web 成品 · 2026-12-14

1. 用户要求继续开发，直接交付可用成品。以 f828b81 为起点，按既有产品决策与四条验收路径接续。主线开发与交付整合 Codex，正式 Web 主责 Gemini 4 Neon，通过本机订阅 CLI 独立净副本取补丁，后端由 Codex 实作。
2. 先复现 B01–B04 目标、跨页恢复、分账号和库存，A01–A03 双入口及无模型，D01–D02 个人记录和多版本续播。当前先接新装、追更及可运行交付，其他改动按需在本文追加。保持已满意布局、原交互、推荐和播放内核不变。候选不做首发强制项。
3. 后端 server/ai/search_and_curate.py、server/ai/radar_sources.py、server/api/v1/m3_router.py、server/api/v1/m35_router.py、server/api/v1/router.py、server/compat/m35_compat.py、server/db/connection.py、server/db/schema.py、server/db/migrate_v3.py、server/caretaker/service.py、server/domains/discovery.py、server/ingest/pool.py、server/ingest/pipeline.py、server/providers/local_dir.py。前端 apps/web/src/components/admin/MigrationWizardPanel.tsx、apps/web/src/pages/LibraryPage.tsx、apps/web/src/pages/RadarPage.tsx、apps/web/src/api/averaV1.ts、apps/web/src/types/amane.ts。测试 tests/test_delivery_radar.py、tests/test_delivery_library.py。交付 tools/build_portable.py、deploy/windows/launcher.py、docs/ai-context/CURRENT_STATE.md、CHANGELOG.md、CHANGELOG.user.md。
4. 涉及公共表、API 和正式 Web，保持旧调用与数据可用，新增字段需兼容升级和回退。单一开发链路，测试用临时数据及独立端口，集成构建和验收按资源锁执行。NAS 仅可撤销、源只读的独立实例。不得碰正式流量、既有数据或线上发布。
5. 主工作区已有 AGENTS、产品愿景及 Web 弹幕改动，保留并分离。弹幕按用户单项决定不跑验收。Neon 初审要求保留原播控、小屏、慢响应隔离和错误可恢复，同意正式 Web 由同一服务托管，实测后再复核。开发临时证据和源码对照放在忽略目录 .avera-local/delivery/。

## 定位后追加的范围

- 后台轮询对不同账号和来源必须保留各自成功时间、失败及取消。补充 server/domains/creators.py、server/ingest/sniffer.py、server/context.py、server/scraper/anime_dlsite.py。沿用已有创作者来源与配置，未配置保持等待，禁自动调用新付费服务。
- 既有库存回归用例 tests/test_wave123_backend.py 的“已拥有”数据只建资料没加文件，按既定库存契约补有源及无源双样本，不降低断言。首次基线另有投屏、字幕、云盘、工具数量反例，复现后逐项登记。
- 追更与库存共用 server/ingest/inventory.py 的真实片源与外部标识对照。多种编号不做片名猜测。仅显式添加动画时访问已启用的动画来源，创作者仅使用原有已配置源及现行管理权限。
- 补齐 server/scraper/stashbox.py、server/scraper/tpdb.py 的失败标记，避免服务返回错误时把缺失做成成功空结果。tests/test_first_run_radar.py 的恢复替身跟随分页参数，保持原断言。
- 分版本续播范围补充 server/compat/router.py、server/domains/playback_history.py、server/domains/media_experience.py、server/providers/emby_jellyfin.py，正式 Web 的 apps/web/src/pages/PlayerPage.tsx、DetailPage.tsx、MinePage.tsx、apps/web/src/api/client.ts、apps/web/src/adapters/transport.ts 及 tests/test_delivery_history.py。保持播放器内核、已在工作区的弹幕修改不变，独立干净补丁合并。
- 同一续播入口还有 apps/web/src/pages/HomePage.tsx。交互按老版保留已知版本一键直达，无法确认的多版本旧记录只在用户点续播时显式选一次。涉及 apps/web/src/types/amane.ts 的通用字段由整合合并。
- 核对旧仓 HistoryPage.ets 原续播及当前迁入的 file_key 映射。续播按作品和已证实的片源分别保留，补充 server/db/backup.py、server/db/import_jvedio.py 的跨库、重复导入保护。旧版本信息缺失不填第一份。
- 可携带成品使用现有桌面图标、deploy/windows/AVera.cs 本机托盘启动器及独立 data。无首次示例数据、无安装服务或自启，未获同意不改其他实例。仅附本地构建工具与启动源码，不入仓第三方二进制。
- 基线复现后补充 tests/test_audit_hardening_batch_b.py 既有投屏范围用例、tests/test_m35_domains_and_compat.py 字幕来源契约、tests/test_design_49b5545_features.py 与 tests/test_m3_ai_caretaker_eco.py 工具清单及云盘缓存。对照新的迅雷变体查询和 64 KiB 首包契约，禁止更改冻结参数、放宽断言或掩盖真实异常。服务端仅在核实必要时补 server/media/streaming.py 和 server/ai/subtitle_providers.py。
- 同一浏览器切换账号时检查 E01。补充 apps/web/src/state/appStore.tsx、apps/web/src/pages/ShortsPage.tsx、apps/web/src/state/shortLikes.ts，按服务器、用户和可见范围分开本机点赞，清除残留的会话查询与界面；不调整推荐公式和已选隐私设置。无归属证明的旧记录保留原件，不主动上传。

## 本机规划增量 · 与在制批次并行

- 18:08 直接读工作区未提交的 [STRM 专项全文](../../DESIGN_STRM.md)、[决策 R11](../../DESIGN_PRODUCT_DECISIONS.md)、[路线图](../../ROADMAP_VISION.md)、[验收](../../DESIGN_PRODUCT_ACCEPTANCE.md)和[数据刮削](../../DESIGN_DATA_SCRAPER.md)增量。侧会话维护这些文件，整合不覆盖、不代提交。接续时须读该版本或更新的全文与旧函数，不能以此登记替代。
- 旧 Amane self-3.0.1.0（246cb61），已查 DetailPage.ets 的版本和设备下载、IngestCard.ets 手动队列及失败项、Downloader.ets 离线任务和字幕、PlayerView.ets 拖动与重试、api/play.py 与 api/stream.py 传输/选源。私有扩展只读核对 server_ext.py 的 enqueue、triage、claim、finish、requeue 与 ingest_worker.py 的扫描、分文件复用、暂存、实体校验与关联。旧版手动入库跳过纯 STRM，和收藏、手机离线分开。仅沿用产品边界及公有能力，不带入私有实现或配置。
- 在本轮接入、追更、续播交叉处复查 S01–S04/T01–T05、T08，开发范围补充 server/providers/strm.py、server/media/metadata_common.py、server/ingest/pipeline.py、server/providers/local_dir.py、server/ingest/inventory.py、现有两组播放路由及 tests/test_delivery_strm.py，以反例确认所需修复。T06–T07 核对执行方与现有承接，阶段 4 另验获取和中断响应。不得自动保存、自动切源、改播放参数、处置原件、重放迁入任务，用隔离样本分清降级与真实完成。

## 用户指定的五份连续交付

按 2026-12-14 18:13 的指示，每完成一份留下独立可启动的程序、压缩包、校验值、恢复办法及实测结果，再继续下份，不将用户验收设为开发前置。首份保留已熟悉的 AVera，聚焦新装、迁移、追更和播放稳定。第二份接内容持续到达与网盘/本地融合，第三份接发现和挑片，第四份接探索、欣赏、收藏和个人记忆，第五份对照主要客户端及全面验收。各份分别留存，版本标记与产品里程碑分开。真实验收边界、未实测项、既有保护和外部授权不随分批改变。

- 首份补充 server/media/cloud_guard.py。仅新接入时明确声明本地占位目录才可启动这类目录的后台跟踪，保留老配置不自动扫描的边界，换目录须重新确认。

- 18:33 Neon 独立复核提出两边的想看、退出后只读备份的恢复、打包程序中的首屏跟进、断链换版及空/权限状态需有证据。接纳，补充同一批次 Windows 托盘启动器的可选拖放复制恢复、两入口同步和整包验收。订阅继承笔记在两个读入口按当前账号的原记录确认归属，旧数据不删不公开。

### 01 已保留 · 2026-12-14 18:49:52 香港时间

- 本机独立目录 `.avera-local/成品/01/`。原包 84,645,483 字节，SHA-256 `df6f029def658c0859dc1c3f41cddd3797ae1337099ddfcf7ab7b05e856f2fff`。解压件 2,521 个文件逐项比对。独立 data，不含测试数据、凭据、开发依赖或第三方 GPL 播放程序。仅本机访问，依赖系统浏览器和已有视频工具，未做代码签名。启动 → 托盘退出 → 只读 data 拖入新解压目录 → 私人记录保留、可改评分 → 再启动仍生效。已有目录与损坏备份拒绝写入。可从旧目录回退，不把新记录反向写回。展示材料 `使用与实测.html` 和 13 张真实截图仅存本机。
- 同批合成媒体实机 Chrome，正式包从中文含空格目录启动。首次授权到首批 9 项 0.36 秒，完成时顺序不变，滚动查全 117/117。空库、不可读目录、受限账号、旧版断链单独走查。脱敏接口 25/25，旧 Amane 3 库 2 作品，两个增量及重复 Jvedio 均无重复，替换与还原 3→0→3，旧数据大小/改动时间保持。Emby 短页、同秒异序退出、外站翻页故障使用受控样本，并未连接实际账号。完整测试库有两个剪辑，关页保留 23、44 秒，六次切换重开正确。Windows 本机版多次校验，非新设备全平台验收。
- 真实 NAS 另起只读隔离实例，首次可查约 0.15 秒，范围请求 206，确认解码。首轮触发内存保护主动撤销。加 1 GiB 约束后独立重跑，10、30、60 秒累计 56、184、338 来源，101.729 秒 498 来源 481 作品，7 组多版。复登收藏与 38 秒对应原版。匿名内存约 193 MiB，未发生 OOM。实例和网络已撤，原服务标识、卷及重启计数不变。不并作同一次真实冷盘浏览器成绩。
- 协作记录：Neon 经本机订阅 CLI 在隔离副本主责 startlocal、continuous、radar、report、resumeui、private、cloudentry、syncui。Codex 采纳两入口刷新和手动换版，去掉多余的重复成功判断与限制手动重试次数，保留原请求代际与手势，不改核心播放参数。Neon 复核要求恢复实测和图证，补齐真实截图由整合端核看，未向评审发送媒体或原图。最终意见为 Windows 首份无新阻断，未替其他客户端确认视觉。
- 本地证据均在 `.avera-local/delivery/`。delivery-suite3、verify-index01、rc01-late、rc01-backup、rc01-migrate、rc01-interrupted、成品 验证01-AVera-switch、nas-cap 等日志。中断、无权限、断链与重启均已实际触发。以合成数据验证外站中断分支，不声称联网覆盖；弹幕沿用用户豁免，不作通过记录。
