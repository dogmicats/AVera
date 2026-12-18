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

### 02 在制 · 2026-12-14 18:52 · 持续到达、云端与本地

- 重读本机 STRM 全文、T01–T08、旧 self IngestCard 及服务器 enqueue、triage、worker 原分支。旧代码、私有部署和配置不入本仓，不将已迁入的历史表变为执行队列。当前示例 favorite_ingest 仅向暂存表写记录，不能宣称真实搬运。沿用现有公开的来源、整理和插件接口。Neon 赞成按原详情及整理接续，要求未授权入口不空转，落位和确认分开。
- 开发范围接续上一批，补充 server/ingest/{local_copies,copy_files}.py、server/api/v1/local_copies.py、server/app.py、server/plugins/manager.py、server/scraper/organizer.py、server/providers/base.py、server/ai/{subtitles,vision}.py、server/media/ 下本地处理与缓存、来源选用，相关库表、路由、连接与测试 tests/test_local_copies.py、tests/test_cloud_materials.py，以及现有来源接入、管理与订阅。服务端只对管理员明确允许的接收库进行逐次、单源、非覆盖式新增。实际试验只用可丢弃的独立目录和人工生成视频。通用储存核对在核心，特定直链取数仅走有授权声明的可停用外部提供方。无执行方只保留播放。无自动转存、不改内核或删除、重命名原件。
- Web 由 Neon 在隔离副本实作，整合范围 apps/web/src/api/{localCopies,averaV1}.ts、components/{LocalCopies,admin/CategorySourceConfigPanel,admin/ScraperQualityOrganizerPanels}.tsx、pages/{DetailPage,PlayerPage,RadarPage,LibraryPage}.tsx 及本机迁移面板、必要类型与状态。目标是原入口可用，不重排已满意布局。第一份始终独立，后续测试不能在其目录运行。

- 19:04 补充 server/plugins/available/owned_http_export 公开可选来源适配及现有插件页。只有管理员配置确切媒体库、自有或获完整保存授权的地址范围并启用后，才允许显式读取一个普通完整文件。不开默认获取，不跟随跳转，不借用播放权限、会话或凭据。上游登录、特定厂商及个人挂载仍走外部扩展。人工测试的临时来源独立本地，样本清理仅限自建目录。

- 第二份补充登记（2026-12-14 19:30）。B02、B04、P05 与 S03 联动，纳入 server/ingest/{pool,inventory,sniffer,source_clues}.py、server/api/v1/{m3,m35}_router.py、server/compat/m35_compat.py、server/domains/media_experience.py、apps/web 的 RadarPage、CreatorWallView、CreatorDiscoverView、伴侣入口 apps/userscript/ 的状态反馈、对应测试及前述相关文件。仅对明确保存的个人线索留来源与回执，不自动请求资源或启用第三方工具。

- P03/P04、P08 与 S01–S03｜01、02 管理与播放｜UX-02-a，2026-12-14 19:36 新增巡检规约后复核本机专用队列为 HIGH_NOT_STARTED，待办和回执为空。不向普通账号转派额外检查。待独立核对关注后检查的实际范围、来源类型选择和观看中断的选择。主线已复现跳往管理首页、拖到未解码处误记秒数，改为来源设置直达和确认画面后再更新位置，分别用实际挂载式受控分段和直链对照。下一步按新证据复核，主线继续，不将专用体验巡检列作通过。

- 19:51 联调发现旧交付日志重复标题（合并为同版本前批小节）及 Windows 本机版关闭窗口后用托盘退出偶发常驻。增补 deploy/windows/launcher.py、tests/test_portable_exit.py，限定本次服务优雅停止和退出复验，不动播放内核、端口、恢复方式或旧归档。02 Neon 正式复核要求消除回归，补齐成品冷启动、跨版恢复、空态及无权限、切源、一键想看与拒收重试证据，明确真实网盘未测。19:47 专用巡检通道仍 HIGH_NOT_STARTED，未借用常规账号。

### 03 衔接准备 · 2026-12-14 19:51 · 打开就知道有哪些值得看

- 正式双端策划已对读 B05、C02–04、P03/04/07。Codex 主张把实际到达、关注原因和未查完的来源带回原页面，看片候选与长期态分离。Neon 独立同意首页/雷达辅助入口、原卡片与详情轻入口，补充以手动确认代替曝光清零、单标签会话保留、未查完分开。保留主视觉、排序、播放、收藏路径，核实手感后回写。
- 接续 02 只在封存后集成。开发范围 server/{db/schema,app,context}.py、server/ingest/{pool,inventory}.py、server/ai/search_and_curate.py、server/domains 与 server/api/v1 下发现、内容变化、选择及本地证据模块，相关测试、便携封装与开发台账。Web 由 Neon 在隔离副本实作，涉及 apps/web/src 下首页、发现、雷达、卡片、详情、路由外壳、原有返回/会话和配套类型、组件、查询；主线复核和实测。不得将单次操作变成默认偏好、代用户阅完或新增强制退出步骤。

### 02 留存 · 2026-12-14 19:59:42 · 内容到达与本地保存

- Windows 本机程序、独立压缩包及 25 张截图留存于第 02 份目录。SHA256 26abed9e30d4940aac3f13e22c8c7490873bdf0bf38160d28c2bb6e5843fe506。解压核对 2527 个文件，实测页 390 / 1366 宽度内容齐全，无横向溢出。开发仓无成品和私人数据。
- 以同源本机样本运行创作者页及伴侣脚本，接收 1 条 2 来源，拒收→确认重试→待文件→实际扫描。非确定作品不误关联。空池和一键想看、普通账号可见与不可保存核对，无越权接收目录。进阶等待从独立的远端 4K、本地 720 中字和 1080 外语，到同一份 1080 中字文件。断开再接入不增条。HTTP 22/22，含拒绝和冲突应答。
- 复现拖动到 89 秒未到达时，旧逻辑错误地把 89 写成已看；仅用解码就绪且非 seeking 的位置，暂停无提示，挂载约 8.49 秒手动接上 7 秒、两版各记 7 和 14；自管 HTTP 206 长等待另剪辑从头，离开无新请求。48,099,813 字节全量保存，合并重复请求，远端关闭后本地按红、蓝、绿画面复核并从 46 秒续播，评级收藏独立保留。双剪辑预览和截帧逐像素取样核对。
- 复现托盘偶发退出迟滞，现场只剩 Server.wait_closed 等待传输收尾，应用未进入关闭回调。Windows 本机限定网络排空，保留生命周期关闭。最终包从 01 跨版带入两账号只读副本，拒损坏拒覆盖。另从原版带入四星、收藏、备注、进度，新版改五星实播重启 5 次再回原版仍四星，未运行的目录内容摘要始终不变。5 次退出 2.78 / 2.69 / 2.57 / 10.06 / 8.75 秒。
- Neon 原意见有条件放行，要求清零回归、整包冷启动、迁入、空态权限、旧想看及异常手动切换证据。主线已逐项复验并留图。上述样本不代表商业网盘或第三方工具兼容认证。专用额外巡检通道留存前仍为 HIGH_NOT_STARTED，待该通道复核。

- 20:12 补充 server/providers/local_dir.py、server/ingest/edition_alerts.py、server/domains/{personal_updates,media_experience}.py、server/api/v1/personal_updates.py 和 Web state/appStore.tsx、components/{Arrivals,Tonight,LocalPreview}.tsx。直接复用既有的来源证明、原卡片标签与按版本预览，只对可见收藏的确定新差异提醒。预览须本人点开、仅本地片源。此批原有主视觉挑片范围、收藏/播放默认值不变。

- 20:31 第三份补登记 server/{context.py,domains/local_samples.py,media/live_portrait.py}，Web styles/amane.css、components/layout/AppShell.tsx、state/appStore.tsx、tests/test_local_samples.py、tools/build_portable.py。旧按偏好挑文件的入口仍保留，用户点确切版取样才要求严格命中。双标签复现同源账号在一个页面注销，另一个页面仍显示媒体与候选，补同源注销清场，不广播用户或内容。Neon 正式交付复核要求补运行时证据，当前待实机补图后回验。

- 20:38 补 apps/web/src/pages/LibraryPage.tsx。候选从第 2530 像素进详情再回能保留，播放后回到 2302，会丢原来一排。只回用当前历史页、相同宽度和列数时本轮测量到的行高，不改变默认筛选与新导航。

### 03 留存 · 2026-12-14 20:46:28 · 发现与挑片

- Windows 实包，压缩包 SHA256 99877983ed72c581836ac45a0302d7aa886fca5fbc41da08ebb207cafed2eab1。校验 2531 个文件，说明实测页 390 / 1366 无横向溢出，32 张图。两个关注同片合一，今天 2 / 离开期 3 / 部分失败独立 1。二页标已读时并发新增仍留未读 13。英语不报中文，收藏新清晰版指向正确绿色源。真实接口 33/33 含未授权拒绝。外站由合成候选与日期、未查完状态模拟，不签全域更新。
- 第 2530 像素回退，修前从播放器回到 2302，修后从详情和播放器都回到 2530，同样的十张卡。主动展开本地四帧，108 秒绿色片段落 51.51 秒，49 秒蓝色剪辑落 22.47 秒。网盘不触发取样。断图可重试、换文件拒跳，受限账号不见原图。开挑片面板保持 9.25 秒后关闭，原 8.5 秒轮播恢复于 8.51 秒。另一页退出前仍有 12 处标题、1 组编号和图片，修后全空。两份程序带入恢复实测，自动化原先只找手输框，被正常出现的头像选择挡住。改走真实账号卡片从头复验。五次重开均正确续播，停止到进程退出 9.07 / 0.74 / 0.88 / 0.73 / 0.66 秒。退回第二份仍四星，新副本改五星，互相未写入。
- 常规 Neon 两次交付复核只认可 Windows Web 合成隔离范围，未签正式完整交付。补 Chrome 无悬停触屏实测，详情更多可连续留 4 部，末张取样展开上下范围 571–817，收起后坐标回到 201,386，滚动量 273 不变。发现 390 宽菜单跑出左缘，单独补一轮修订。托盘偶发 9 秒与已知活动连接排空现象相符，不推断该次必为同一原因。原生设备和真实外站仍待核。
- B03 / 01｜原订阅池追更习惯｜B03-01-v1，专用巡检 2363791a7b911edc0bd0｜首次未查还叫重试，实际范围需核｜未改原行为｜390 真实成品初次追更对照｜HIGH_RESERVE_WAIT 待复核｜主线等专用回执，不借普通账号。

### 03 窄屏修订登记 · 20:50

- 按正式交付复核的触屏反例，补 Web pages/DetailPage.tsx 既有更多菜单定位和 components/media/PosterCard.tsx 键盘可达性。390 无悬停设备点四部可操作却菜单左端超出屏幕，额外遮住底部。原 03 已留存，修订另存，不覆盖。

### 04 登记 · 2026-12-14 20:51 · 作品与画面重逢

- 同一开发与主线整合批次继续，独立保留前 3 份，沿用 integration-build、sandbox-8780 资源锁。当前只处理 C01/C03/C07、D01/D02/D04 与 P06–P10 的交叉。按原先入口对照。阶段代号仅为连续成品序号，不表示总纲里整个阶段或 Native 端已经过验。
- 已读旧 self 版 CollectionSheet、RatingStars、MyCommentsPage、MyAnnotationsPage 的载入保存、撤销、作品和版本分组跳转，以及原 collections/highlights 服务端实现。旧批注和弹幕基底边界不变。依托既有表与原操作，新增只能看本人的记录汇合、回看时复核原版。Neon 认为评分旁常驻入口会挤，接受改在原有记录区和我的内自然露出。有证据的单条件换向提案进图片查看器，原图和不可确定保持原样。原推荐与播放器内核冻结。
- 主线负责 server/domains/{media_experience,discovery,personal_memory}.py、server/compat/m35_compat.py、server/api/v1/*memory*、server/ai/vision.py、server/{context,app}.py、server/db/{schema,connection}.py、相关 tests 与 tools/build_portable.py。前端按隔离实作陆续回收 Web components/{overlays/LightboxModal,PersonalMemory,ExploreStill}.tsx、pages/{DetailPage,MinePage,PlayerPage}.tsx、api/{client,personalMemory}.ts、types/amane.ts 及必要的同题适配。与早先未提交的五处前端接线分开保留。

### 03R 留存 · 2026-12-14 20:55:01

- 触屏模式旧版点更多时实际字列越过左缘。修订后 390 宽菜单位置 12,385.5，大小 224×370。末项可滚到，原动作未删。无鼠标选四部，第四部展开再收起同坐标，反向 Tab 可达且普通 Tab 仍收放。五次独立升级重开 2.49、2.79、2.50、2.68、9.20 秒退出，仍有一次等待网络排空的时长，说明中提示托盘消失后切换版本。校验 SHA256 8feca288ad16758ba4da726c9780382dac75a02fc263ac7796817071aea4e04b。03 和 03R 不相互覆盖。专用通道仍为 HIGH_RESERVE_WAIT。

### 04 留存 · 2026-12-14 22:16:16 · 探索与个人记录

- Windows/Web 应用配套本机资料共 39 张图，启动时不带测试数据。SHA256 87158c5306d96198c33b63f77e3dbd1e9138672b9adad8371f7f1175bec4823a。Windows 并排模式仍只绑定回环；04 正式运行与 02 已启动实例分地址、分目录，不访问其资料。13 部测试片中剧照第 2 张保留，换演员后返回 988 / 1078。无模型时复用原章节，单版直达，多版选定后到达，目标 21.375 秒分别为 21.40 与 21.50。
- 同部 75 / 95 秒的两版各留 18.25 秒，实播命中 18.26 / 18.28，逐个删除互不影响。两窗同一清单 1→3→2，4 星与 2 星冲突保留 4，取消仍可用。服务实际写入后本机拦掉回执，再点重试只有一条。另测成功提交两条同文仍有两条。三标签退出一起关闭，另一人同库可见己方笔记、原截图不可用。旧库全量、两增量、回退后，6 个来源文件逐字节未变，找回旧版第 60.06 秒。分开整部和首帧起的片段、保留两条片段的时点、备注和日期，HTTP 19/19。原设计仅限当前页重试去重，关闭未提交的草稿不会保存。
- 升级使用 03R 原包的临时副本，只换本机监听地址；五次关闭重开为 2.80 / 2.62 / 10.57 / 3.39 / 2.92 秒，退出后再操作。最慢一次与既往连接等待现象相符，未单独定位。原目录四星、新目录五星，41–44 秒可续且互不修改。
- Neon 初评提出异常态、窄屏遮挡、并发、整包和换号；实现后复评要求另做净版。重复运行净版核心路径，八组均走到终点。丢回执末次截图时列表重绘使临时节点失效，统一锚定稳定输入框后复验且补查总数。净版独立 ZIP SHA256 86973691f4186d2ebd5d9ac2c7ad46871f85d5f503e462c5d7fd2151d1c5e043。本机成品保留原有 5 处弹幕接线，不替其他会话提交。另存此次可构包源码输入散列 9b17789eacf6bf8583dd88c5eccd061d7412470a2075559d09ed59634dcc1b3c。重建时本机隔离目录需把 node_modules 置于 Web 工程上层，避免扫描多余样式。独立复建的 4 项网页资源和 app 下全 165 文件与成品逐字节一致。Neon 对分开标明两包后仅本地留存有条件认可；对列表刷新后焦点存疑，已在交付包两种宽度额外实测，第一条提交期间输入第二条，响应后输入、两次焦点均保留。其未亲测，弹幕豁免未重开。手机竖屏侧栏置于画面下方属布局调整，本轮不改。专用通道 HIGH_RESERVE_WAIT，无代签。

### 05 登记 · 接续 04 留存 · 主要客户端同一路径

- 功能归属　用户在 Windows、浏览器、鸿蒙和 Android 之间换设备，能找到同一作品和同一版，看到自己留下的变化，家中大盘初用不被模型或全库整理卡住。按 P01–P10、逐页对齐矩阵和设备证据分开判定。继承原分支而非重写。
- 任务　Codex 主线整合、服务端和运行验收；Gemini 4 Neon 独立隔离副本前端实施与复核。plan05 同意先锁正式 Web/Tauri 基线，再核对三端登录、可见首屏、marks、模型可用性、版本、订阅和个人记录。采用已登记的 m4/harmony d687907、m4/mobile 99d8953 整合，桌面 6f70f45 已在 main。合并前对齐主线。保留各端原播放内核和经过打磨的默认。
- 路径　导入范围为 git diff --name-only main...m4/harmony -- apps/harmony docs/ai-context/acks/agent-harmony.md 及 git diff --name-only main...m4/mobile -- apps/mobile docs/ai-context/acks/agent-mobile.md 的已有逐文件清单。原有构包流水线不发布、不触发、不改。首轮本地构包和同库对照。按实测差距在该登记补记后续具体文件。
- 公共件　仅主线整合会话维护开发台账和当前交接。策划总纲只读，未提交规划和前端原有改动保留。阶段编号不改版本。:8780 与集成构建沿用已持锁，设备另取锁并逐次检查授权。
- 并发与证据　已交付目录不动。发现正在运行的 02 后改用独立本机回环地址及独立合成资料。真机不删、不替换正在使用的个人安装或数据。无设备或授权时，明确区分可运行构包、桌面模拟渲染和真机证据。候选和异议不占用实际验收结论。

- 05 · 同库时长与原版基线　主线 ebc8d19 与两分支原树逐文件相同。模拟器实际首页标题仍为旧名，合成条目 2 分钟显示 2 小时，保留原线格式与历史客户端，补秒的明确字段与读取换算，对原播放内核建校验。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/common/Safe.ets`、`apps/harmony/entry/src/main/ets/common/Types.ets`、`apps/harmony/entry/src/main/ets/common/Util.ets`、`apps/harmony/entry/src/main/ets/pages/HomeTab.ets`、`apps/harmony/entry/src/main/ets/pages/AboutHubPage.ets`、`apps/harmony/entry/src/main/ets/pages/AboutPage.ets`、`apps/mobile/lib/core/models.dart`、`apps/mobile/lib/core/formatters.dart`、`server/compat/router.py`、`server/compat/m35_compat.py`、`server/domains/discovery.py`、`tests/test_native_parity.py`、`tools/check_native_parity.py`、`apps/mobile/test/native_parity_test.dart`。

- 05 · 片库列表　同一个作品的首页、列表、详情分三处组装，补列表的秒字段，旧字段和值不变。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/domains/query_builder.py`。

- 05 · 观看记录与按版续看　同库 13 部 0 观看，但安卓继续观看与个人页都取回全库，稍后再看与收藏条件亦不正确。对齐已有真实取数、退出保存与选版逻辑。播放页仅保存进度/生命周期，不改播放器初始化、手势、画面或选项。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/core/api_client.dart`、`apps/mobile/lib/core/models.dart`、`apps/mobile/lib/pages/home_page.dart`、`apps/mobile/lib/pages/collections_tier_stats_pages.dart`、`apps/mobile/lib/pages/profile_page.dart`、`apps/mobile/lib/pages/player_page.dart`、`apps/mobile/lib/pages/detail_page.dart`。

- 05 · 同作品不同剪辑　对照 self-3.0.1.0 的原始进度上报与切换两处，专项 S02、T08。播放器仅接进度的保存与读取，不变更取流内核、手势、解码、弹幕或播放配置，保留原完播位置、单次从头播和用户手选。仅原版号与授权来源，无自动替换。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/common/Types.ets`、`apps/harmony/entry/src/main/ets/common/Safe.ets`、`apps/harmony/entry/src/main/ets/common/Store.ets`、`apps/harmony/entry/src/main/ets/common/EditionProgress.ets`、`apps/harmony/entry/src/main/ets/pages/DetailPage.ets`、`apps/harmony/entry/src/main/ets/pages/PlayerPage.ets`、`apps/harmony/entry/src/main/ets/view/PlayerView.ets`。

#### 05 第一轮同库证据　2026-12-14 22:55:54 HKT

- 合入快照 ebc8d19。两开发分支已合入 93f10bd，主线索引逐个路径与两个原生工程、各自登记对照，366 文件零差异，未引入构包流水线。原播放参数首次单列指纹，守住正片、悬浮与刷一刷原有差别。Harmony SDK 的 hwdec 入参为布尔，无法据此断言底层实际 auto-safe / keep-open，仍需对应 ARM 真机。Flutter 也分开保留初始化与属性应用入口。检查仅证明与原代码一致。
- 合成库 13 部 11 位。04 隔离副本，首屏 13 张、DEMO-501 在鸿蒙模拟器实版页面中收藏后在网页同一账号收藏与记录各返回 1 条，默认有图演员列表空、取消有图筛选的接口 11 位。鸿蒙模拟器 1320×2232 使用同页同资源，去掉不兼容 x86_64 的原 ARM 动态库，未替换播放器页面，不能算播放验收。原始首页及详情 2 分钟读成 2 小时，HomeTab.ets:1236 旧名；Safe.ets 原样读取 runtime，安卓同样混用秒/分。Neon nativeA 分支按服务端可选秒字段与旧 Amane 分钟区分，保留旧 runtime；秒字段由同一影片投影直接提供。构包与时长、列表、详情、收藏、稍后、观看记录、内核变化反例通过，需补端内复验。
- Android 本机 x86_64，独立隔离。debug 包实装与安装文件字节一致，启动停在图标，Flutter 日志指向 kernel binary 无效；常规三架构 release 包有原 media_kit，能首次进入合成账号登录页。设备在资源压力时退出，不能归因为应用故障。登录、播放仍待实测。05 此处保留的是中间开发记录，不作为一份交付。

- 05 · 真实回包样例与生成物　原样核对款式常量，仅生成的 Dart 文件固定 LF，跨平台继续逐字节比对。补真实含续播版号的合成数据、不同版和无版号选择分开断言，不改原有详情的四条验收断言。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/test/live_and_visual_audit_test.dart`、`apps/mobile/lib/theme/avera_tokens.dart`、`apps/mobile/.gitattributes`、`packages/design-tokens/.gitattributes`。

- 05 · 当前可见卡片与无模型　Flutter 只上报当前可见作品的本机整理优先级，能力未就绪不显示空入口，已有小说继续能读。保留原版选择、播放器选项及所有布局，播放器只加播放状态的优先级通知。测试补在 native_parity_test.dart。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/core/api_client.dart`、`apps/mobile/lib/core/experience_focus.dart`、`apps/mobile/lib/pages/detail_page.dart`、`apps/mobile/lib/pages/app_shell.dart`、`apps/mobile/lib/widgets/poster_card.dart`、`apps/mobile/lib/pages/home_page.dart`、`apps/mobile/lib/pages/library_page.dart`、`apps/mobile/lib/pages/player_page.dart`。

- 05 · C 补充　同一部片跨端换版本后，首页和历史入口不沿用列表旧秒数。保留完整播放后的历史入口从头与手选、截帧、章节显式起点。对真实 ArkTS 纯函数固化回归。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/HomeTab.ets`、`apps/harmony/entry/src/main/ets/pages/HistoryPage.ets`、`apps/harmony/tests/edition_progress.test.cjs`。

- 05 · 用户网页复验 H　明确授权调整首页推荐，左侧竖海报与固定信息，右侧清晰长动图，继续观看不挡画面。保留已打磨操作及默认开关。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/pages/HomePage.tsx`。

- 05 · 用户实测 · 首页与演员后台　首页长画幅单次舒展播放，与短竖封及旧手选片段并存。演员动态肖像按已入库的本地来源分轮取帧，区分信箱黑边、未取到帧、工具缺失与没有匹配，旧图库门槛不变。不读网盘或站外视频。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/media/live_portrait.py`、`server/media/portrait_verify.py`、`server/compat/m35_compat.py`、`server/compat/router.py`、`server/domains/query_builder.py`、`tests/test_live_previews.py`。

- 05 追加用户实际复验（网页+同源多端）：① 站外热门网红图组取代原单头像，仅替换人物墙展示，不抹手选头像。② 按用户澄清热门成人短剧、多来源、站外热度与本人已收分离，沿用嗅探和追更。③ 桥段改用对应场景图，缺图不破，合并重复胶囊与卡片。④ 演员剧照过滤印刷占位、克制加动态预览，单人正脸误报查因。⑤ 公用标签与“我的标签”完全分开，包括旧 Amane 迁入、筛选和详情。⑥ 首页左侧固定竖海报及文字，长清晰动图与续看分区。⑦ Docker 挂载与 Windows 本机首次连接、建库、路径各自引导。仅以上体验获变更授权，旧包原样保留，修订版本单独可运行恢复，后续五端联动。

- 05 · 演员重试　单次没有合适画面后，下次点选从别处继续抽看，不重复查同几秒。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/domains/discovery.py`。

- 05 · 桥段与演员剧照　优先对应章节时间的画面，实拍剧照备选，坏图、印刷占位和不可见作品不填充。沿用已签名图片入口和本地动封缓存，限制并发和磁盘占用，不因打开页面读取网盘视频。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/media/scene_art.py`、`server/ai/subtitles.py`、`server/compat/m35_compat.py`、`server/api/v1/m35_router.py`、`server/api/v1/m3_router.py`、`server/domains/discovery.py`、`tests/test_scene_art.py`。

- 05 · 桥段图片签发　桥段与原图、剧照共用现有的图片签发与权限检查，地址在响应阶段生成，缓存不保留签名。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/context.py`。

- 05 · 用户实测 · 桥段和演员网页　桥段只保留一组相关入口，按章就绪后显示真实画面，无图可读可点。演员剧照剔除印刷占位及破图，轻量加入经用户已有开关允许的缓存动封。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/components/media/SceneArt.tsx`、`apps/web/src/pages/HomePage.tsx`、`apps/web/src/pages/DiscoverPage.tsx`、`apps/web/src/pages/ActorDetailPage.tsx`、`apps/web/src/pages/FacetsPage.tsx`。

- 05 · 个人标签　实测意见明确要求“我的标签”和影片标签分开。对照 self 分类、剧照与旧 metadata_user_tags，保留自建分类功能。新增逐账号个人标签增减与查阅，同名不合并，来源不明的老记录不猜分，旧库可对照重导，不自动写原始库。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/db/schema.py`、`server/domains/personal_tags.py`、`server/providers/legacy_amane.py`、`server/db/migrate_v3.py`、`server/domains/query_builder.py`、`server/domains/discovery.py`、`server/api/v1/router.py`、`server/api/v1/m35_router.py`、`server/api/v1/personal_memory.py`、`server/compat/m35_compat.py`、`tests/test_personal_tags.py`、`tests/test_wave123_backend.py`。

- 05 · 标签网页　在作品详情随手添加我的标签，标签页呈现本人专属分区，和公共分类同名时保持两组结果独立。个人标签正文不进入地址栏。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/components/PersonalTags.tsx`、`apps/web/src/components/PersonalMemory.tsx`、`apps/web/src/pages/DetailPage.tsx`、`apps/web/src/pages/FacetsPage.tsx`、`apps/web/src/pages/LibraryPage.tsx`。

- 05 · 本地人物墙　按用户认可的站外网红多图效果，把片库网红的单头像卡改为多画面预览，手选和编辑入口保留，站外入口和其他演员布局不变。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/components/media/CreatorWallView.tsx`、`apps/web/src/components/media/CreatorDiscoverView.tsx`、`apps/web/src/api/averaV1.ts`。

- 05 · 本地多图组　沿用站外榜已有按可见作品交错取图的方法，优先实际作品画面和去重，绝不拿站外未收录人物图充本库。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/domains/creators.py`、`tests/test_scene_art.py`。

- 05 · 热门短剧界面　站外发现新增热门短剧，支持多份公开榜单及粘贴、嗅探更新、关注、分集核对与主动留存。可见动作按权限，既有网红热榜不变。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/pages/DiscoverPage.tsx`、`apps/web/src/components/media/ShortDramaView.tsx`。

- 05 · 热门短剧多源嗅探　多来源公开榜单按剧名归组保留不同集和版本，按文件标识与订阅池及创作者线索去重。只对本人主动留存的明确条目进入订阅池，不猜自有、不自动下载；真实榜位与普通收集分开，旧结果失败时保留。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/app.py`、`server/db/schema.py`、`server/ingest/short_dramas.py`、`server/api/v1/short_dramas.py`、`server/ingest/pool.py`、`server/ingest/source_clues.py`、`tests/test_short_dramas.py`。

- 05 · 安装与路径引导　区分 Windows 便携服务、Docker 与直连客户端，从首次设置、后台空库、旧库导入到已有目录编辑均以实际服务端为准。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/components/admin/ServerPathGuide.tsx`、`apps/web/src/components/admin/MigrationWizardPanel.tsx`、`apps/web/src/components/admin/CategorySourceConfigPanel.tsx`、`apps/web/src/pages/AdminConsolePage.tsx`、`apps/web/src/components/overlays/GlobalOverlays.tsx`、`apps/web/src/pages/MinePage.tsx`。

- 05 · 退出与夜间任务　并排验收在夜间复现托盘退出卡住，已定位定时字幕任务仍在依次联网，允许当前读写收尾，退出不再接下一来源和作品，不能把未完成任务算成功。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/app.py`、`server/caretaker/service.py`、`server/ai/subtitles.py`、`tests/test_portable_exit.py`。

- 05 · 鸿蒙首屏优先与无 Key 体验　按屏幕内实际可见卡片上报，播放中让路，无生成服务时保留已缓存故事，跨账号和切后台释放。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/common/ExperienceFocus.ets`、`apps/harmony/entry/src/main/ets/view/PosterCard.ets`、`apps/harmony/entry/src/main/ets/pages/HomeTab.ets`、`apps/harmony/entry/src/main/ets/pages/DetailPage.ets`、`apps/harmony/entry/src/main/ets/pages/StoryModePage.ets`、`apps/harmony/entry/src/main/ets/view/PlotChaptersBlock.ets`、`apps/harmony/entry/src/main/ets/entryability/EntryAbility.ets`、`apps/harmony/entry/src/main/ets/common/Store.ets`、`apps/harmony/entry/src/main/ets/pages/PlayerPage.ets`。

- 05 · 部署环境与选盘　用服务端安装方式告知客户端本机盘符还是容器路径，Windows 只列可选盘符不自动读取内容，Docker 维持已授权挂载浏览，保护已配置路径与只读默认。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `deploy/windows/launcher.py`、`deploy/Dockerfile`、`server/api/v1/router.py`、`server/config.py`、`server/providers/install_paths.py`、`tests/test_install_paths.py`。

- 05 · 短剧榜单格式　沿用既有 RSS 解析，短剧输入单独读取来源自带榜位与季集字段，排除图片附件，不改变创作者线索。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/ingest/sniffer.py`。

- 05 · 鸿蒙首页视觉　同步已实测网页反馈。保留横滑、原按钮、色彩与现有选择范围，海报和资料独立，右侧或上方清晰预览，只有正在看的主卡上报。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/common/Types.ets`、`apps/harmony/entry/src/main/ets/common/Safe.ets`、`apps/harmony/entry/src/main/ets/view/HeroBanner.ets`、`apps/harmony/entry/src/main/ets/pages/HomeTab.ets`。

- 05 · 鸿蒙前后台和账号切换　整合 Neon 回执后核对焦点和能力响应的并发隔离，在已登记源文件修正，按实际 ArkTS 适配器做回归。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/tests/experience_focus.test.cjs`、`apps/harmony/entry/src/main/ets/common/ExperienceFocus.ets`。

- 05 · Flutter 首页预览　沿已整合的鸿蒙 HeroBanner、HomeTab 对齐，保持焦点、续看与手势。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/pages/home_page.dart`、`apps/mobile/lib/core/models.dart`。

### 04R 留存 · 2026-12-15 00:55:00 · 首页观赏、短剧发现和个人标签

对应 a54efa9。Neon 负责 Web 隔离补丁并给出有条件的本机留存意见，提出纯净版、慢图与离屏、故障保留、同浏览器部署区分以及归档重导缺口。Codex 后端与整合，按上述意见补测。带本机五处弹幕草稿的包仅供本机留存，主线未暂存它们。净版和随包页分别实测六条入口，含双来源、断图、超时、暂停和有续播窄屏。没有把前端模拟或假脸当成识别验证。保留缺口为真实外站与真人样本、移动端同步，继续 05。Windows SHA-256 29c99b160383c1a9a492d90aff89a54c380a6ccddc7fb7fea2a8dffc78efb1d3。NAS SHA-256 6a631e661cde39d6de483d6ff773e910f756745da01638e90421e61e0f30b8bb。离线归档恢复后再跑，独立数据，未替换原服务。

- 05 · 窄屏和字体缩放回归　保留现有十页审计，另验 320、390、720、1024 等宽度和大字体，防边框挤占内容。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/test/live_and_visual_audit_test.dart`。

- 05 · Windows 桌面并排运行　为已有 Windows 并排体验增加对应的桌面连接，显式 --isolated 只从独立配置连接本机并排模式，不自动找设备、不读取或写入普通登录信息，普通启动不变。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/desktop/src-tauri/src/lib.rs`。

- 05 · 跨端联调的续播和截帧回执　桌面真实播放时发现返回后短时旧进度和截帧失败原因被抹去，原地修订 Neon 交回的代码，双份隔离始终保留，播放器冻结参数不动，待额度恢复后再复核。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/api/client.ts`、`apps/web/src/pages/PlayerPage.tsx`。

- 05 · 首页预览补齐与延迟请求　实包 /user/home.hero 有预览而每日榜无，优先前者，缺图和浏览器一致只为当前可见项按需准备，保留减少动态效果与静态选择。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/pages/home_page.dart`、`apps/harmony/entry/src/main/ets/view/HeroBanner.ets`、`server/compat/m35_compat.py`。

- 05 · 真实素材的有效像素与重试时刻　NAS 同一只读样本 20 部 236 个可读时刻，59 个单人脸中 25 个因占比落选。仅对像素足够、清晰、高置信且完整的脸补验实际裁切尺寸，维持单脸与原身份门槛，不动人工肖像，不记录图片或身份。重试要真正去另一组时间。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/media/live_portrait.py`、`tests/test_live_previews.py`。

- 05 · 演员反差页和剧照墙同一组可见作品　模拟器实测鸿蒙默认先走反差翻面，需让翻面两侧沿用与剧照相同的可见范围、真实图片检查和单次预览，保持翻面比例与手势，给移动端返回真实作品标识。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/ai/vision.py`、`server/media/scene_art.py`、`server/domains/discovery.py`、`server/compat/m35_compat.py`、`server/api/v1/m3_router.py`、`tests/test_scene_art.py`。

- 05 · 安卓系统导航遮住底栏　720×1560 三键系统导航下实机模拟器截图裁掉悬浮底栏下沿，按真实系统安全区避让，不改布局、图标或滚动隐退。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/pages/app_shell.dart`、`apps/mobile/test/live_and_visual_audit_test.dart`。

- 05 · 鸿蒙演员页两条入口　保留写真翻面和换一组，沿用已签名可见剧照，动图只在少量剧照可见时出现，加载失败不留破图。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/ext/actors/ActorDetailPage.ets`、`apps/harmony/entry/src/main/ets/view/ContrastFlipCard.ets`、`apps/harmony/entry/src/main/ets/ext/actors/ActorTypes.ets`、`apps/harmony/entry/src/main/ets/view/StillsWall.ets`。

- 05 · 桥段卡片与版本跳转　安卓实屏五个空白计数，保留鸿蒙片段与影片去向，卡片显示真实横图，跳转以单一可识别的原片源为准。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/PlotTagPage.ets`、`apps/harmony/entry/src/main/ets/common/ChaptersApi.ets`、`apps/harmony/entry/src/main/ets/ext/facets/FacetsTab.ets`、`apps/mobile/lib/pages/discover_page.dart`、`apps/mobile/lib/widgets/plot_wall.dart`、`apps/harmony/entry/src/main/ets/pages/HomeTab.ets`。

- 05 · 恢复桥段代表幕与原有兼容字段　对照旧 self 的 plot_chapters 正文，次高分达到 2.2 的代表幕也应保留。现有不命中就硬取第一幕的链接改留影片，不报一个假落点。修复影片数量、章节说明与缩略图回退，兼顾旧版移动端和超过五百个桥段的详情。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/ai/subtitles.py`、`server/compat/m35_compat.py`、`tests/test_scene_art.py`。

- 05 · 安卓首帧与续播回执　隔离模拟器两类真实图形环境下复现有进度无画面、续播 29 秒偶发从零、关闭页面仍旧记录。对照既有鸿蒙原码处理，不改播放内核、参数、后台授权与手势。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/pages/player_page.dart`、`apps/mobile/lib/pages/detail_page.dart`、`apps/mobile/lib/core/playback_progress.dart`。

- 05 · 演员剧照动图间距和切换保护　鸿蒙模拟器上反差背面最先两张一起动。和网页相同，少于四张仅播放一张，多时优先间隔三张，不重复同作品。筛选和翻页重建只保留当前用户的图片选择。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/common/StillMotion.ets`、`apps/harmony/tests/edition_progress.test.cjs`。

- 05 · 桥段收藏刷新与切号　已在沙盒复现点击爱心接口返回已收藏，刷新列表无标志且卡片掉图。使用已有按账号收藏数据恢复标志，切分类与切号不接收旧请求。。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/compat/m35_compat.py`、`tests/test_scene_art.py`、`apps/harmony/entry/src/main/ets/ext/facets/FacetsTab.ets`、`apps/harmony/entry/src/main/ets/common/ChaptersApi.ets`。

- 05 · 演员页轻动态 / 续播验证　对齐已在鸿蒙验证的翻牌及画面停留规则，覆盖移动小屏、切号、补跳、输出失败和退出后进度。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/pages/actors_page.dart`、`apps/mobile/lib/widgets/contrast_flip_card.dart`、`apps/mobile/lib/widgets/stills_wall.dart`、`apps/mobile/lib/core/models.dart`、`apps/mobile/lib/widgets/still_motion.dart`、`apps/mobile/test/plot_wall_test.dart`、`apps/mobile/test/playback_progress_test.dart`、`apps/mobile/test/still_motion_test.dart`。

- 05 · 移动端还原小窗上下文　核对小窗恢复到全屏时同条片源进度，保持内核参数、锁屏安全与手势不变。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/core/playback_bridge.dart`、`apps/mobile/lib/pages/app_shell.dart`。

- 05 · 私有标签双端　延续我的标签与资料标签分开，不混合过滤或写回，保留待下载原快捷路径。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/DetailPage.ets`、`apps/harmony/entry/src/main/ets/ext/facets/ItemFacetBlocks.ets`、`apps/harmony/entry/src/main/ets/ext/facets/PersonalTags.ets`、`apps/mobile/lib/pages/detail_page.dart`、`apps/mobile/lib/pages/discover_page.dart`、`apps/mobile/lib/pages/library_page.dart`、`apps/mobile/lib/widgets/personal_tags.dart`。

- 05 · 演员翻面素材　旧翻面截图用四对空地址代表剧照，新版会剔除，采用真实解码的几何样本，保留原翻牌断言并增加全失效检查。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/test/live_and_visual_audit_test.dart`。

- 05 · 热门短剧移动端　对照 Web 双来源服务、首页已有发现及原生路由，按剧与分集区分追更与留池，不代人外发。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/ShortDramaPage.ets`、`apps/mobile/lib/pages/short_drama_page.dart`、`apps/harmony/entry/src/main/ets/pages/HomeTab.ets`、`apps/mobile/lib/pages/home_page.dart`、`apps/harmony/entry/src/main/resources/base/profile/main_pages.json`。

- 05 · 移动端个人标签回归　同名公开标签、单用户收回、切号丢弃、旧服务权限受限和窄屏放大覆盖。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/test/personal_tags_test.dart`。

- 05 · 创作者多图原生端　把用户认可的站外多图与片库创作者体验接在同处，来源区分、权限和失败回退。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/CreatorsPage.ets`、`apps/mobile/lib/pages/creators_page.dart`、`apps/harmony/entry/src/main/ets/pages/HomeTab.ets`、`apps/mobile/lib/pages/home_page.dart`、`apps/harmony/entry/src/main/resources/base/profile/main_pages.json`。

- 05 · 短剧多源对账　多份线索不等同于多集，普通用户与管理端分别走通，延用 Web 的候选和落池边界。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/components/media/ShortDramaView.tsx`、`apps/mobile/test/short_drama_test.dart`。

- 05 · 返回私签牌墙　鸿蒙设备实测个人卡片摘签后服务返回1但退回仍列2，按签变更刷新，保留未改时滚动。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/ext/facets/FacetPage.ets`、`apps/harmony/entry/src/main/ets/common/Store.ets`。

- 05 · 标签计数联动　追加私签变动计数通知，不带标签名字，原待下载变动处理保持不变。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/ext/facets/FacetsTab.ets`。

- 05 · 仅由用户打开短剧来源　网页线索只给用户点按打开，与 Web 对齐，系统浏览器隔离，禁止自动打开或把站外页面当订阅资源。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/pubspec.yaml`、`apps/mobile/pubspec.lock`。

- 05 · 创作者双端回归　核实多图补位、片库与站外不混、榜单来源角标、窄屏放大、普通账号不出现管理动作。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/test/creator_cards_test.dart`。

- 05 · 桥段、章节与版本对齐　沿用 Neon 主导的详情、版本选择与片段页面补齐进入条件。未能证明时间线唯一时，明确当前时间点和版本，再由用户单次选择，保留已选默认和退出习惯。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/DetailPage.ets`、`apps/harmony/entry/src/main/ets/pages/PlotTagPage.ets`、`apps/harmony/entry/src/main/ets/common/Types.ets`、`apps/harmony/entry/src/main/ets/pages/SearchPage.ets`、`apps/harmony/entry/src/main/ets/pages/StoryModePage.ets`、`apps/mobile/lib/pages/detail_page.dart`、`apps/mobile/lib/pages/discover_page.dart`、`apps/mobile/lib/widgets/plot_wall.dart`、`apps/mobile/test/chapter_target_test.dart`。

- 05 · 片段素材与准确时间　替代图只放可点开的提示，台词和标题仅在一处，保留桥段毫秒级原始位置。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/ext/facets/FacetsTab.ets`、`apps/harmony/entry/src/main/ets/view/PlotChaptersBlock.ets`。

- 05 · 离开期间和今天　按 03 的既有事件语义和精确版本查看，未查完另列，只明确操作才标记本页或加想看。供移动端返回可见作品的定位键。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/ArrivalsPage.ets`、`apps/mobile/lib/pages/arrivals_page.dart`、`apps/harmony/entry/src/main/ets/pages/HomeTab.ets`、`apps/mobile/lib/pages/home_page.dart`、`apps/harmony/entry/src/main/resources/base/profile/main_pages.json`、`server/domains/personal_updates.py`、`tests/test_personal_updates.py`、`apps/mobile/test/arrivals_test.dart`、`apps/harmony/entry/src/main/ets/common/Types.ets`、`apps/harmony/entry/src/main/ets/pages/DetailPage.ets`、`apps/mobile/lib/pages/detail_page.dart`。

- 05 · 同名文件识别　安卓实装只读到同名文件和接近的体积，沿用服务已有片库可读名称和时长区分，不暴露底层路径。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/core/models.dart`。

- 05 · 个人记录找回　把作品、收藏、清单、笔记和喜欢的时点串回原版，普通观看记录保留。跨版、权限、晚到和空结果不误播，私密检索不进入地址栏。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/MyMemoriesPage.ets`、`apps/mobile/lib/pages/my_memories_page.dart`、`apps/harmony/entry/src/main/ets/pages/MyContentPage.ets`、`apps/mobile/lib/pages/profile_page.dart`、`apps/harmony/entry/src/main/resources/base/profile/main_pages.json`、`server/domains/personal_memory.py`、`tests/test_personal_memory.py`、`apps/mobile/test/my_memories_test.dart`。

- 05 · 鸿蒙角标与回看还原　同一条到达提醒，服务与内容 1 条未读、3 条今日动态，鸿蒙页签却常为 0。核实首次加载、切页、显式标记、保存版本与折返后更新。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/pages/ArrivalsPage.ets`、`apps/harmony/entry/src/main/ets/pages/MyMemoriesPage.ets`。

- 05 · 观影记录搜索去重　两端同一条批注在命中和摘要中重复。对齐 Web 折叠时仅展示命中的一句，展开后看全文。鸿蒙点搜索时释放输入焦点。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/pages/my_memories_page.dart`、`apps/mobile/test/my_memories_test.dart`。

- 05 · 带盘迁移后的本地封面与坏图补位　本机从 s05c 资料副本迁至 s05e 时，三张自动截帧实际已随资料复制，引用仍指向旧目录，导致新服务拒绝，首页与列表六处破图。按归属只使用当前资料目录，不放宽读取边界，不覆盖手改，不触碰相邻旧副本。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/pages/HomePage.tsx`、`apps/web/src/components/media/PosterCard.tsx`、`apps/web/src/components/media/CardArtwork.tsx`、`server/media/managed_paths.py`、`server/db/connection.py`、`server/context.py`、`tests/test_managed_paths.py`、`tests/test_api_smoke.py`。

- 05 · S 路径补登记　截帧生成写入与播放同一已配置的图片目录，旧库只读、按需解析，不自动改库根和文件记录。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/ingest/pipeline.py`。

- 05 · T 本地动态肖像与无照片静态回退　实测新建片库只有作品没有写真，Web 首次与换一帧均有 29 帧，切回静态却空白。复核旧 self 与 Web，缺照片时用已生成片段同源静帧，保留原有写真和静态优先，补齐鸿蒙与 Flutter 从本地作品显式生成、重试与静态切换，过多本地作品重试不会总查同六部。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/ext/actors/ActorDetailPage.ets`、`apps/harmony/entry/src/main/ets/ext/actors/ActorTypes.ets`、`apps/mobile/lib/pages/actors_page.dart`、`server/media/live_portrait.py`、`server/domains/discovery.py`、`server/compat/m35_compat.py`、`tests/test_live_previews.py`、`tests/test_actor_portrait_copy.py`、`apps/mobile/test/actor_portrait_test.dart`。

- 05 · T 同一肖像的取图范围补登记　两套现役入口沿用既有账号片库权限。旧动态肖像无来源标记时，不给无法确定权限的账号增加作品画面入口。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/api/v1/m35_router.py`。

- 05 · T 动图复用　整合删去重复的滚动和生命周期监听。头像使用已有剧照组件的可见性检测和服务端已签名图片，保留初始字和静态图，原有剧照默认行为保持不变。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/mobile/lib/widgets/still_motion.dart`。

- 05 · U 演员入口实际空页　鸿蒙样本 12 位，默认女且有头像时显示换搜索词，选「不限」实际只查无头像。保留默认，修正错误条件和无结果指引，避免旧请求覆盖新条件。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/ext/actors/ActorsTab.ets`。

- 05 · U 对齐有头像筛选　合成演员生成后详情中动静都有，按「有头像」仍是 0 项，提交「无头像」反而收回首帧。将可阅读的本地首帧计入筛选，区分账号可见范围，保留未指定筛选时分页与手选头像优先。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/domains/discovery.py`、`server/media/live_portrait.py`、`tests/test_actor_portrait_copy.py`。

- 05 · U 返回演员墙的头像　鸿蒙同页生成后第一次返回仍显示姓名首字，重筛才看到静态首帧。只替换当前账号及同一位演员的头像，不全量刷新清空后续分页或更改筛选。Flutter 同步，网页沿用原有刷新。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/harmony/entry/src/main/ets/ext/actors/ActorDetailPage.ets`、`apps/harmony/entry/src/main/ets/ext/actors/ActorTypes.ets`、`apps/harmony/entry/src/main/ets/ext/actors/ActorsTab.ets`、`apps/mobile/lib/pages/actors_page.dart`、`apps/mobile/test/actor_portrait_test.dart`。

- 05 · V 同人缺图、动图出错及系统减弱动态　与两端同一演员对照时发现电脑未悬停前是黑框，已有动态时静态图节点直接被换掉，失败后点回动态无法重试。保留有图布局、生成与手动选择，按现有剧照减少动态策略收口。真实桌面与网页分别复测。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/pages/ActorDetailPage.tsx`。

- 05 · W 多来源短剧分集与榜位　同一份带明示剧名、季集和榜位的条目，经一般创作者索引会丢掉剧集字段，同集多来源只存一份，无法核对排名。按用户多来源短剧要求，限定在短剧保留上游证据、按文件去重并按来源指明榜位，保留原有创作者查询行为。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/ingest/sniffer.py`、`server/ingest/short_dramas.py`、`tests/test_short_dramas.py`。

- 05 · X 来源管理同一口径　安卓实包同张卡显示两家来源，管理页只有「站外索引」一项，单独移除会同时丢另一家。按来源单列结果、更新时间与失败提示，真实移除只影响所选结果。保留由用户显式手动嗅探已启用索引、订阅池独立和旧快照兼容。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/ingest/short_dramas.py`、`tests/test_short_dramas.py`。

- 05 · Y Windows 本地图片读取与用户移动副本　增量复查实测 WinError 32，来源已关闭、入库已完成，后台海报取帧仍持有本地副本。以实际 FFmpeg 读到第一帧后移动对照，原路径不能移动，只读且允许移动的同文件输入在相同时间点得到一致画面。限定为本地后台海报与预览帧，不触及播放、源类型、授权或保存算法。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/media/ffmpeg_guard.py`、`server/media/fingerprint.py`、`tests/test_windows_local_frames.py`。

- 05 · V 演员参演作品窄屏　同一演员实测网红页宽度 390，演员页实际内容 522，参演作品的搜索与排序被整体强制不收缩。只处理演员页窄屏的工具位置，不全局改公共页头，不改宽屏操作。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/pages/ActorDetailPage.tsx`。

- 05 · Z 桥段没有可确认图片时的请求　跨端同一部双剪辑样片，库里只有海报，网页仍向单一版本的取帧入口请求，复现 404。保留原台词、版本选择和过滤范围。按当前页元数据排除已知取不到的帧，优先有画面的同桥段作品，横图回退也过校验，保留无图桥段可进。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/media/scene_art.py`、`server/ai/subtitles.py`、`tests/test_scene_art.py`。

- 05 · V 首页个人动态入口　同页对表时从我的观影记录返回首页，左上角今日动态实际被后绘制的整宽工具栏挡住。保留现有入口、抽屉、行为、触控和宽屏布局，让它和同排工具一起自适应换行，再测有无提示、换一批、挑片范围和继续观看。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/pages/HomePage.tsx`、`apps/web/src/components/Arrivals.tsx`。

- 05 · V 跨演员的迟到结果与剧照开关　单一挂起的肖像提交切到下一位，下一位按钮变为生成中、收到上一人的成功提示且静态偏好 0 变 1。肖像失败后点暂停剧照，剧照仍在动，并意外重试肖像。沿用 Neon 已提交的独立叠层、首字、无障碍与布局，将迟到操作按演员身份隔离，保留两处正常的共享偏好，验证旧页和返回。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `apps/web/src/pages/ActorDetailPage.tsx`。

- 05 · Z 无时间码旧桥段兼容　全量对照发现，旧库只有横图没有片段时间时仍约定为 /api/v1/media/thumb/ 下的作品级图片。保留旧的路由契约和普通封面行为，作品级桥段图增加单独的 scene 档，复用横向剧照校验，不兜底海报。补充无时间码实图验证，不改原断言。同一主线、公共件与独占锁沿上，前端由 Neon 在隔离副本，主线整合复测。登记 `server/api/v1/router.py`、`server/ai/subtitles.py`、`tests/test_scene_art.py`。

### 05 留存 · 2026-12-15 07:14:53 · 在不同设备找回同一部作品

整合依据 `c76a3b4`。Codex 主责服务端与整合，Gemini 4 Neon 经本机 CLI 使用订阅，不启用额外付费额度。中途额度不足时保留待复核项，恢复后使用隔离源码副本继续实作。最后一批演员页的八段候选与首页工具经独立审阅和实测整合，另补跨演员请求与剧照开关互不串扰。没有传送用户资料。原本机五份弹幕相关草稿没有进主线提交，体验包保留这部分原样，干净主线另做运行验证。按用户决定免验弹幕。未改规划文档、既有服务、播放参数或数字版本，未推送、打标或发布。

**意见和裁定**　普通交付评审 peer-release5、peer-rc5T、peer-verifiedV5 要求补首页亮度和预览、三端同页、权限回退、NAS 导入与浏览器选目录、实包和手机后台证据。Neon 认为只有补足可恢复的实包证据后才可本机留存，反对以模拟器和合成数据代替全端终验。整合采纳。复核覆盖八档宽度、慢图、无图、禁用动态、演员切换、无权限、真实 NAS 隔离目录、同一片库同一资料的三端对比和最终解压。留存后再将实包结果脱敏交由 Neon 复核，peer-complete5 同意限定本机可回退交付，维持不同意正式放行。Neon 未亲阅整套截图与成品，对齐及异常判断只据本次材料。专用体验巡检 B03-01-v1（动画系列的单项重试与全部检查）仍在保留额度等待，未据此修改默认行为，接手先核对回执。

**运行与恢复**　完整体验包 2,655 个文件，另存 Windows、桌面、NAS、Android 与鸿蒙单件，96 张实屏和 18 组可点击的场景说明，随附逐件校验与可逆步骤。Windows 便携服务只在本机使用。手机和桌面联看用相同 NAS 与账号。选择本机盘符或容器内 /media 由正在提供服务的一端决定。Windows 两次从解压副本重做资料隔离，真实 NAS 离线镜像 15 层归档前与重新导入后复测，每轮 HTTP PASS 117 / FAIL 0。退回原资料为 18.25 秒的红帧，新副本为 41.50 秒的蓝帧。临时卷已清理，媒体只读，原服务未切换。七份 Windows 包已重新核对校验值及解压。证据只存本机，见 .avera-local/成品/05/使用与实测.html、.avera-local/成品/成品目录.html 与 .avera-local/delivery/ 下 s5twin03、nas05F、vwallFinal、dt05win 和 delivery-suite18 等对应记录。

**跨端证据**　同一份调试 APK 在 Android 模拟器两次切后台无响应，现场线程经 FlutterJNI.nativeSurfaceChanged、WindowSurfaceVk::destroy 到模拟器 libvulkan_enc 的 on_vkWaitForFences。只调整模拟器图形设置后，连续四轮实播、切后台、返回、暂停、退出与重开通过。保留真机复核，不推断硬件结果。桌面原生播放与网页重新打开同一长版，短版 54.9 秒未被覆盖。鸿蒙 x64 模拟器核过界面、权限相关可见状态、数据联动和版本选择，无 ARM 播放库。留存后于 2026-12-15 07:21:37 复核设备门、授权目标、操作锁、API 26、ARM64、旧包不存在和交付包签名。使用未加覆盖、降级或授权选项的首次安装。设备核对到唯一目标包，构建号与架构相符，屏幕仍休眠。保留本机调试包，未唤醒或启动，真机播放未验。安装摘要仅存本机 phone05gate.log。Flutter 测试 47 项、鸿蒙脚本 9 项及冻结校验通过，不能替代真机。

**接续**　使用各端真机补 Android 切后台与鸿蒙 ARM 实播，补苹果端。用具备来源和使用许可的实际热门成人短剧榜单检验分季、分集、去重及更新，覆盖跨日变化。当前只用两路受控榜、两路索引和三份普通公开短片源，不填假名次或默认订阅。NAS 只读 20 部抽样只说明肖像候选范围扩大，未判定真人身份命中。真实商业网盘还需单独核验。以上均为本机阶段留存，完整产品验收仍开放。

### 05R · 站外成人 AI 短剧主动发现与追更 · 开发登记

- 功能归属　用户希望像黄果更新表一样直接看热门成人 AI 短剧，不能再把自行找源和导入设成使用前提。P03、P04、P10。保留原始 05 和所有已满意入口。
- 当前任务　从 main `8858f44` 接手。旧 self 检索无相同短剧追更实现，沿原热门短剧、个人动态、站外榜单和公开资料请求实现。核对公开更新表、实际分集、进度差、取消与跨账号。Codex 负责后端与主线集成，Gemini 4 Neon 在独立干净副本给最小前端修改并做普通交付复核。网页先验，再同步移动端。未修改生产服务。当前工作区已有的五处弹幕相关草稿及策划与发布角色内容各自保留。
- 取舍　Neon 建议首屏优先可核对剧目、按账号看新集，导流页只作进度参考，原导入独立保留。整合采用。公开详情由站方标号决定，分集按钮仅通往明确对应的来源网页。只读取公开文本，不代登录或取视频。榜单、已核对选集、个人已留和已入库不混用。定时检查以主动追更为前提。额度受限的专用体验复核另记。
- 具体路径　后端与单测 `server/ai/vision.py`、`server/ingest/drama_catalog.py`、`server/ingest/drama_tracker.py`、`server/api/v1/short_dramas.py`、`server/domains/personal_updates.py`、`server/db/schema.py`、`server/context.py`、`server/app.py`、`tests/test_drama_catalog.py`、`tests/test_drama_tracker.py`。网页及桌面 `apps/web/src/components/media/ShortDramaView.tsx`、`apps/web/src/components/media/DramaCatalog.tsx`、`apps/web/src/pages/DiscoverPage.tsx`、`apps/web/src/components/Arrivals.tsx`。移动端 `apps/mobile/lib/pages/short_drama_page.dart`、`apps/mobile/lib/pages/drama_catalog.dart`、`apps/mobile/lib/pages/home_page.dart`、`apps/mobile/lib/pages/arrivals_page.dart`、`apps/mobile/test/drama_catalog_test.dart`、`apps/harmony/entry/src/main/ets/pages/ShortDramaPage.ets`、`apps/harmony/entry/src/main/ets/pages/DramaCatalog.ets`、`apps/harmony/entry/src/main/ets/pages/HomeTab.ets`、`apps/harmony/entry/src/main/ets/pages/ArrivalsPage.ets`。
- 公共件与并发　`CHANGELOG.md`、`CHANGELOG.user.md`、`docs/ai-context/acks/web-delivery.md`、`docs/ai-context/CURRENT_STATE.md`由主线统一维护。按需取得集成构包、沙盒和设备锁。生产隧道只做本次用户单独授权的连接器恢复，无上线授权。网页实包使用隔离资料，不能覆盖用户真实安装。

- 兼容探测　补登记 `server/ingest/short_dramas.py`，旧查询只多返回站外目录可用标志，老服继续显示原来源页，普通读取不发站外请求。

- 多端实测纠偏　鸿蒙的追更角标需在异步返回后更新。Android 原有 `home_page.dart` 中甄选标题和特色标记在测试宽 320、字体 1.8 倍时超出 23 像素，沿用原文字、间距和点击范围，仅在放不下时允许换行。未触及播放设置。

- 授权与实机差异　用户单独确认可在备份且验证回退后切换 NAS 的 AVera、验证公网。仅该服务，保持原站和隧道。隔离实测发现电脑可达的两家选集在 NAS 直连不可用。增补两家能直接联网且有选集的公开分类，合计四个独立目录。各保留来源身份，重复目录和仅能安装应用的入口不充作选集。按原路径同步多端。

- 现网预检　外网入口使用固定脚本路径且已命中长缓存，源站更新后老标签仍可能取得之前的客户端。补登记 `tests/test_web_asset_version.py`，沿用已登记的服务入口，为网页入口引用加与内容匹配的标识，旧固定路径继续可用，保留子目录部署与本机客户端路径。隧道在切换前曾再次丢失连接，单独跟进用户授权，未改路由。

- 断点复核　用户在切换前追加字幕批量自动检索的中断重开验证，线上旧任务已结束。补登记 `server/ai/subtitles.py`、`tests/test_subtitle_resume.py` 及既有数据库迁移、服务启动/退出。对照旧 self 的 `extensions/public/subtitles/server_ext.py` 及现有自动检索原函数。真实部署另按用户最新授权仅将 NAS 上当前 AVera 的两个媒体挂载持久配置为可读写。逐库只读、自动整理、写回开关均沿用用户设置，验收副本仍只读。

– 追加接单（2026-12-15 10:24，主线整合）发布同伴反馈片库年份条件保存为分组后失效。先在独立安装包复现，核对旧 self 筛选规则与网页保存、预览、首页和分组成员。登记 `server/domains/query_builder.py`、`server/domains/smart_groups.py`、`server/db/connection.py`、`server/db/schema.py`、`server/db/release_year.py`、`tests/test_group_years.py`，必要时由 Neon 单独复核并薄改 `apps/web/src/pages/LibraryPage.tsx`。仅修正已表达的年份限制，手动加入、排除和可见性规则保留。

– 追加接单（2026-12-15 10:54，主线整合）用户明确个人验收只认 NAS 上的 8780，其他环境只能作为预检。此前已将含双栏首页的运行镜像切至该入口，核对到真实预览有非宽屏画幅。登记 `apps/web/src/pages/HomePage.tsx`、`apps/harmony/entry/src/main/ets/view/HeroBanner.ets`、已登记的 Flutter 首页及网页片库，在原版双栏上保留完整预览边缘、海报和手动加入的成员。根据用户刚刚明确委托，额度恢复前 Codex 暂代前端，暂停双 Gemini 相关调度，不补签独立评审。

– 补登记 `apps/web/src/api/averaV1.ts` 仅声明已有的分组手动加入字段。网页保留旧服务的年份回显能力，手工指定例外时按服务端成员展示，额外筛选依旧生效。

– 根据用户要求将 NAS 8780 设为这条交付线的实际验收入口，补登记 `tools/verify_web_delivery.py`、`tests/test_web_delivery.py`。只读取交付首页及固定的两份应用资源，逐个对照实际交付包，识别旧容器、子路径失效或同一版本的缓存偏差。检查不使用账户，不修改部署，不代替实际界面验收。

### 05R · 2026-12-15 11:44:07 交付

- 用户可感知结果　实际入口桌面上左边海报和资料，右边预览完整展示，继续观看单独在下。公开分集和参考榜分开，手动来源还在。年份分组在重开后与预览一致。延续用户满意的原体验，不将演示数据写入个人库。
- 核验　先后两次切换，第二次修非标准宽高比。隔离实包初测与重新载入各 157 项，真实入口两路径 18 项，容器内 8 项；实际入口内置示例核 320、390、1024、1280、1440 宽。分集在同机独立数据卷初次 72、加载后 137，参考榜各 10。追更、补集、撤回、不同账号、网络失败用可控样本。新旧分组 20→3，手动例外后再筛选。强停和正常退出两种字幕批次恢复到末项，原来已结束的线上批次未重跑。
- 归档　2,625 文件核对解压内容和摘要，包含 60 张合成资料实屏，桌面、Android 与鸿蒙模拟器、Windows 本机、NAS。恢复点独立保存，未外发。移动真机和 iOS、来源实际跨日更新、上游字幕匹配准确率、旧批次缺少原始清单的逐项续作都不作已验证。原弹幕专项按用户决定免测。之前存在的五处前端草稿随本机体验环境保留，未纳入本次提交。
- 协作与设计　早期 Neon 选集和展示建议已采纳。后续用户明确临时改由 Codex 代前端，未补签。对照 self 源码与外发分支历史，另附离线自动更新提案，检查与安装分权、服务与客户端分开，兼容更新优先保新资料。未启用或更改现有升级通道。

### 05R2 · 站外来源个别失效与就地恢复 · 2026-12-15 11:48 接单

- 用户要求　一个外链失效不应显得整个功能失效，给出在原处尽快修好的办法。按原主线开发角色，Codex 暂代前端。从 9aeac11 继续。旧 self 未提供同一短剧路径，沿原实现小步修。实测移除已有追更所在来源会中断整页，单一来源失败时原“查新”会访问 6 个目录。原全局入口保留，增补按失败来源重试和同一剧的显式重新找链接，其他来源同名条目只做候选，保留已读、追更及授权。用户未要求安装第三方可执行插件，不加下载或任意跳转，其他模块本次只做边界审查。
- 登记　`server/ingest/drama_catalog.py`、`server/ingest/drama_tracker.py`、`server/api/v1/short_dramas.py`、`tests/test_drama_catalog.py`、`tests/test_drama_tracker.py`、`apps/web/src/components/media/DramaCatalog.tsx`、`apps/mobile/lib/pages/drama_catalog.dart`、`apps/mobile/test/drama_catalog_test.dart`、`apps/harmony/entry/src/main/ets/pages/DramaCatalog.ets`。沿原开发台账、主线交接、资源锁和本机成品目录。先服务端和网页实包，再验证两移动端，对照 8780，保留 05R。

### 05R2 · 补登记发现页图片与抽卡故障 · 2026-12-15 12:18

- 使用同一成品“发现 → 热门短剧”时复现旧的额外剧照引用不存在、部分历史图不在当前允许目录，导致图片损坏。正常图和布局不改，只处理不再可用的候选。同期发现 Flutter 抽卡请求未注册路径，也缺少正确的详情导航字段。延续用户要求，不能因某个失效入口让整项功能不可用。沿用实装的剧照接口和旧 self、鸿蒙的来源内容，保留原播放器与账号边界。
- 追加登记 `apps/web/src/pages/DiscoverPage.tsx`、`apps/mobile/lib/pages/library_page.dart`、`apps/mobile/test/still_recovery_test.dart`、`server/domains/media_experience.py`、`tests/test_still_recovery.py`。不扩大本地图片可用目录，不引入新站点。复核共享接口旧字段及已有抽卡、动图、桥段、收藏。

### 05R2 · 入口与恢复核验 · 2026-12-15 12:53:02 留存

- 交付　香港时间 12:43:52 切换。切换前先用副本往返演练，再留独立恢复点。运行实例检查 8/0，内网与公网 18/0。12:57 复查仍一致，两个主挂载可读写，旧挂载保持只读，逐库偏好不变。管理员直达初次点「查看站外新剧」，从发现页主动进入沿用上一版逻辑。未代用户授权，也未写演示订阅。公开登录前仍有原成员选择入口，未更改隐私设置。
- 局部恢复　同机隔离卷真实站点核对 137/0（含轮询），四个分集目录首批 72 条，追加后 137 条，另两张参考榜各 10 条，均为目录记录数。注入单源故障后重连原站读回 24 条，余下五个目录不变。各站抽一部核对选集。旧页恢复、停用、两部未读保留和同名版本另用可控资料复核。链接复核成功不代表原站视频能播放。来源改路径的精确匹配用样例验证。整站换域仍需维护者适配。
- 客户端　网页、桌面、Android 与鸿蒙模拟器核验，故障界面截图均用虚构资料。Android 复查媒体库切换与点图进详情，网页复查坏图补位、连续候选损坏及同址恢复。真实 NAS 首页内置示例核对五种宽度。移动真机、iOS 与跨日追更仍待核验。独立服务初次及重新加载离线包分别核验 157/0。保留前份成品，本次 2,636 文件核对解压内容和摘要。五份旧弹幕前端草稿随本机实包保留，未纳入本次提交，弹幕专项沿用用户免测决定。
- 后续维护　追更、状态、权限和修复入口归本体。随附站点由项目维护，第三方可由具名作者维护。独立验证、更新、撤回规则为提案，未下载可执行插件。九类依赖逐项清单随本地体验包留存。建议优先处理查缺和嗅探的部分失败、个人来源换址预检、远程播放原连接恢复、下载交接不确定时先查状态再重试。没有将其他模块的审查记作完成开发。用户授权 Codex 临时代前端，Neon 独立复核待额度恢复。

### 05R3 · 站点适配与独立规则更新 · 2026-12-15 13:38 接单

- 功能归属　用户要求网站换域名无需更新整个 AVera，其他外站沿用同一处理方式，仍在真实 NAS 验收。主线开发与整合从 c067b7d 接续，按用户授权 Codex 暂代前端。沿旧 self 的雷达清单与扩展故障隔离、现有热更新、镜像池及追更实现就地扩展。旧地址还在三端跳转限制、抓取适配与历史条目里，单改域名常量不够。
- 手上任务　站点插件限定为数据规则。管理者在原入口检查修复、查看变化、验证、应用、撤回。按来源识别版本和维护者，支持脱离整包的本机与订阅分发。不得对未知地址自动授信，不重写个人账号、带凭据服务、签名媒体或播放内核。先核实真实用到的来源，再按适配类型接入。Web 先行，移动端核对目标与更新。切换前独立验证变更、撤销和恢复。用户媒体读写及既有偏好保持。
- 登记服务与测试　`pyproject.toml`、`server/context.py`、`server/app.py`、`server/plugins/site_adapters.py`、`server/plugins/site_defaults.json`、`server/plugins/site_rules.py`、`server/plugins/site_updates.py`、`server/api/v1/site_rules.py`、`tools/site_pack.py`、`server/ingest/drama_catalog.py`、`server/ingest/drama_tracker.py`、`server/ingest/short_dramas.py`、`server/api/v1/short_dramas.py`、`tests/test_site_rules.py`、`tests/test_site_api.py`、`tests/test_site_drama.py`。
- 登记其他来源　`server/ai/radar_sources.py`、`server/ai/search_and_curate.py`、`server/ai/subtitle_providers.py`、`server/ai/subtitles.py`、`server/ingest/sniffer.py`、`server/scraper/rule_packs.py`、`server/scraper/mirrors.py`、`server/scraper/adapters.py`、`server/scraper/engine.py`、`server/scraper/anime_dlsite.py`、`server/domains/discovery.py`、`server/domains/creator_visuals.py`、`server/domains/creator_enrichment.py`、`server/media/image_proxy.py`、`server/scraper/trailers.py`、`tests/test_site_integrations.py`。
- 登记客户端　`apps/web/src/components/admin/SiteRulesPanel.tsx`、`apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`、`apps/web/src/components/media/DramaCatalog.tsx`、`apps/web/src/components/media/ShortDramaView.tsx`、`apps/web/src/api/siteRules.ts`、`apps/mobile/lib/pages/drama_catalog.dart`、`apps/mobile/lib/pages/account_workbench_page.dart`、`apps/mobile/lib/pages/site_rules.dart`、`apps/mobile/test/site_rules_test.dart`、`apps/mobile/test/drama_catalog_test.dart`、`apps/harmony/entry/src/main/ets/pages/DramaCatalog.ets`、`apps/harmony/entry/src/main/ets/pages/SettingsPage.ets`、`apps/harmony/entry/src/main/ets/pages/SiteRules.ets`。
- 公共项与并发　`CHANGELOG.md`、`CHANGELOG.user.md`、`docs/ai-context/CURRENT_STATE.md`、`docs/ai-context/acks/web-delivery.md`。触及应用装配、依赖、各端共用数据，不改版本与规划，不合并其他会话的发布、规划及已有五处弹幕草稿。留意跨来源耦合、在途响应、私有地址和确认后地址变化、已有手工镜像、端缓存和回退。构包、设备和 NAS 先取得资源锁。

### 05R3 · 补登记 personal

- 个人来源与公共目录分开处理，原地只重查一份榜单，或先试读替代地址、明确确认后在原条目替换，防止误清关注或越权显示地址。保留原全量和粘贴入口。
- `apps/mobile/lib/pages/short_drama_page.dart`、`apps/harmony/entry/src/main/ets/pages/ShortDramaPage.ets`、`tests/test_site_personal.py`。

### 05R3 · 补登记 repairLinks

- 按失败来源提供修复入口；影片嗅探复用原有去噪、未发售保护和查询通路，支持只补查公开失败项；不重试投递、不修改播放器或人工配置。
- `server/api/v1/m3_router.py`、`apps/web/src/api/averaV1.ts`、`apps/web/src/components/admin/ScraperCenterPanel.tsx`、`apps/web/src/components/admin/SubtitleWorkbenchPanel.tsx`、`apps/web/src/components/media/CreatorDiscoverView.tsx`、`apps/web/src/components/media/CreatorWallView.tsx`、`apps/web/src/components/SiteRepairLink.tsx`、`apps/web/src/pages/RadarPage.tsx`。

### 05R3 · 补登记 sitePage

- 鸿蒙站点规则页从设置和故障来源推入，返回时刷新对应短剧目录。
- `apps/harmony/entry/src/main/resources/base/profile/main_pages.json`。

### 05R3 · 补登记 mobileEntry

- 账户页按管理员可见条件进入「站点规则」，使用系统文档选择器单次选取签名规则包，无需扫描手机存储。
- `apps/mobile/lib/pages/profile_page.dart`、`apps/mobile/pubspec.yaml`、`apps/mobile/pubspec.lock`。

### 05R3 · 2026-12-15 16:13:21 留存

- 范围　主线接续 c067b7d。用户指定 Codex 暂代客户端与主线，Gemini 高额度恢复前停调，独立复核待补，不记双端共识。登记中无需实际修改的 `server/ai/radar_sources.py`、`server/ai/subtitles.py`、`server/scraper/rule_packs.py` 与 `apps/mobile/lib/pages/account_workbench_page.dart` 沿用旧实现。客户端账号入口按最终补登记落在个人页。
- 交付　39 项适配由 6 项短剧与 33 项其他公开站点组成，按站点身份去重，一项可跨功能。Web 和桌面由「插件」管理，短剧能从站外设置或故障行进入。Flutter 从个人页进入，鸿蒙从设置进入。后端集中核对、版本切换、订阅和缓存。线上没有公开维护者频道，订阅流程用受控来源验证。维护者可通过本地工具与独立签名目录发布，不提供远程可执行代码。只有兼容的分集与榜单读取方式可独立增加短剧站。
- 验证　真实 NAS 通过独立镜像恢复、临时库与浏览器断网回退、真实资料副本升降演练，16:04:12 切入现用入口。实际服务只读核对两份修订，不代替用户决定。隔离实例的签名试读、安装、重启、离线撤回与重新启用分别判定。最终用实际网络接口及路由校验断网，临时实例与临时卷已移除。真实站点访问到列表、详情与分集，未实播。真实服务与隔离核对数字见开发日志。
- 留存　独立保留 Windows 本机端、桌面端、NAS 离线镜像、APK、HAP、25 张实屏、维护指南、随附签名包和脱离仓库运行的离线工具。整包与解压文件逐项核对，上一份保留。移动端验证用专用模拟器，HarmonyOS 的 ARM 签名包与测试用 x86 模拟器包分别保管。原有五处页面工作区变动只随本机包验证。无对外推送、正式版本、公开发布或新端口。
- 后续　优先复核外站身份、分集和原功能效果，保持更新与启用分离。真实维护频道的托管、具名维护者与密钥交接另行决定。私人网盘、模型和带账号连接仍留在原设置。正式发行前补主责复核、真机及 iOS 证据。

### 05R4 · 2026-12-15 16:54 主线接单，网页版 22 条实测整改

- 归属　用户授权按 22 项原反馈直接整改并分批备份、复核后更新 NAS 指定入口，保留原数据。本轮 Codex 开发角色暂代客户端与后端，Neon 高额度恢复前暂停，待独立复核。
- 任务　A 先做首页与首次进入、返回、可见动态、今晚候选与旧待看、片库与分组、筛选和个人评分。B 核对待审来源、等待与资源获取、资料与手动挂接、创作者与短剧。C 肖像、预热、剧照探索、片段章节。D 分集、远端读取、本地保存与入库管理。逐项用真实入口检验，包括新用户。不扩展至发布、改主规划或更换播放内核。
- 公共件与并发　主线以 430a9d7 为基线。原有五个非本轮的客户端差异单独留存并随工作区验，独立验证干净树。共用登记、首页、用户状态、查询与卡片按批串行整合。保护外部文档和发布目录。获锁后用隔离实例及介质副本演练，原媒体挂载权限不变，不写原件、不改鉴权、隧道或旧版。以下为 A 初始路径，增量先补登记。

- `docs/ai-context/CURRENT_STATE.md`。
- `CHANGELOG.md`、`CHANGELOG.user.md`。
- `apps/web/src/App.tsx`、`apps/web/src/api/client.ts`、`apps/web/src/types/amane.ts`、`apps/web/src/design/shortcuts.ts`、`apps/web/src/state/appStore.tsx`。
- `apps/web/src/components/Tonight.tsx`、`apps/web/src/components/Arrivals.tsx`、`apps/web/src/components/layout/AppShell.tsx`、`apps/web/src/components/media/PosterCard.tsx`、`apps/web/src/components/discover/DiscoverParityPanels.tsx`、`apps/web/src/components/overlays/GlobalOverlays.tsx`。
- `apps/web/src/pages/HomePage.tsx`、`apps/web/src/pages/LibraryPage.tsx`、`apps/web/src/pages/DetailPage.tsx`、`apps/web/src/pages/DiscoverPage.tsx`、`apps/web/src/pages/MinePage.tsx`、`apps/web/src/pages/ActorDetailPage.tsx`、`apps/web/src/pages/ActorsPage.tsx`、`apps/web/src/pages/AdvancedFilterPage.tsx`、`apps/web/src/pages/FacetsPage.tsx`、`apps/web/src/pages/RadarPage.tsx`、`apps/web/src/pages/AdminConsolePage.tsx`。
- `server/api/v1/personal_updates.py`、`server/domains/query_builder.py`、`server/domains/discovery.py`、`server/compat/router.py`、`server/domains/personal_updates.py`。
- `tests/test_personal_updates.py`、`tests/test_feedback_filters.py`。

### 05R4 · A 补登记

- 同一筛选条件应在片库、分组预览和分组重开中一致。首页与缓存、影片清晰预览、切页等待和资料状态沿用既有组件。应用内预览无远端读取，继续遵守缓存上限。

- `server/domains/smart_groups.py`、`server/domains/library_traits.py`、`server/media/live_portrait.py`、`server/compat/m35_compat.py`。
- `apps/web/src/api/averaV1.ts`、`apps/web/src/api/warmRoutes.ts`、`apps/web/src/components/media/SourceBadge.tsx`、`apps/web/src/components/media/QuickActions.tsx`、`apps/web/src/components/home/HeroPreview.tsx`、`apps/web/src/components/LibraryFilters.tsx`。
- `tests/test_home_preview.py`。

### 05R4 · A 个人记录

- 评分在「我的」可查最近评分时间与分数，详情保留原评分与可回看的个人记录。

- `apps/web/src/components/PersonalMemory.tsx`。

### 05R4 · A 首屏短预览

- 已完整重读 STRM 专项及旧 self 对应入库、设备离线和整理入口。短预览走既有本地选源和资源限额，保留手选画面与原有动图通路，跳过远端，不动播放内核。

- `server/media/hero_preview.py`。

### 05R4 · A 导航与选择范围

- 实测窄屏顶栏挤压。统一频道与分组呈现，保留原跳转和用户自建项，按需收起低频项。新增分组复用片库条件，旧分组语义与私密范围不动。

- `apps/web/src/components/media/ContentChannels.tsx`。
- `server/api/v1/groups_router.py`。

### 05R4 · A 首次进入与返回路径

- 仅在能浏览的账号中预取小份页面数据，页面离开和账号切换取消未发任务。回退保持当前条件，新保存的视图按账户分开。

- `apps/web/src/api/warmRoutes.ts`、`apps/web/src/pages/ActorsPage.tsx`、`apps/web/src/state/appStore.tsx`。

### 05R4 · A 补充反馈 23

- 用户追加分类页主切换胶囊过小。继续由开发主线代前端，保留六类语义、排序、收藏和标签归属。

- `apps/web/src/pages/FacetsPage.tsx`。

### 05R4 · A 指定已有文件

- 待资料可在文件页查既有嗅探与主动找链接，由管理员核对文件原归属和新条目再改、可撤销。只动文件关联，不重写媒体、合并条目或迁走个人记录。纳入原扫描器复查。

- `server/domains/source_assignment.py`、`server/providers/local_dir.py`、`server/providers/base.py`。
- `apps/web/src/components/SourceFinder.tsx`、`apps/web/src/api/averaV1.ts`。
- `tests/test_source_assignment.py`。

### 05R4-A · 2026-12-15 18:03:52 · 首屏、片库、今晚候选、动态和评分

首屏与片库等第一批已更新 NAS，独立成品 05R4-A。实测见对应开发台账。剩余包括订阅提前补资料、创作者与短剧、待审与下载、演员与收藏、分集及本地保存，新增小说改进。按用户安排由 Codex 暂代前端，高额度 Neon 恢复后独立复核。

### 05R4 · N 视觉小说与同幕对读

- 用户追加多视角与单一视角的文笔落差，提供同一作品新旧两份导出。以本机只读文本及备份摘要核实，二者同在原有长篇路径，不能把退步归为换模型。正文与文件不得入仓。已对照旧 self 版小说的成章、全书规划、分段执笔、台词与缓存源码。长篇共用逐章规划，区分全书与逐章视角，保留短速览、旧图文、插画、定位、只读旧稿及导出。用户未要求调用真实付费模型，内部回归仅走本机受控材料。
- 开发主线按用户安排代前端。只改故事相关代码，不接管字幕作业或改动播放参数。

- `server/ai/subtitles.py`、`server/ai/novel.py`、`server/ai/story_shelf.py`、`server/compat/m35_compat.py`。
- `apps/web/src/api/client.ts`、`apps/web/src/api/demoData.ts`、`apps/web/src/pages/StoryModePage.tsx`、`apps/web/src/components/StoryReadings.tsx`、`apps/web/src/types/amane.ts`。
- `apps/harmony/entry/src/main/ets/common/ChaptersApi.ets`、`apps/harmony/entry/src/main/ets/pages/StoryModePage.ets`。
- `apps/mobile/lib/core/api_client.dart`、`apps/mobile/lib/pages/detail_page.dart`。
- `tests/test_novel_craft.py`、`tests/test_story_editions.py`。

### 05R4 · N 连续写作与弱网保护

- 三端新增非阻塞等稿，用户主动生成才能申请任务，去重不重试，读稿、切回和导出不调用模型；局部并发与失效验收。

- `server/ai/story_jobs.py`。
- `tests/test_story_jobs.py`。

### 05R4 · N 备选大纲模型与实证对照

- 默认完全跟随小说写文方案。仅在管理端既有高级设置按需指定另一方案；跟随既有预算、服务商与隐私规则，不自动切换，不新增模型请求。

- `server/ai/llm_core.py`。
- `apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`、`apps/web/src/pages/AdminConsolePage.tsx`。
- `tests/test_wave123_backend.py`。

### 05R4 · B 待审来源、等待语义与接收工具

- N 已独立封装并在隔离副本对读。B 核对旧脚本、分池与接收边界。可确认的旧来源和大批历史记录分开显示，既有决策不迁移、不重放。等本地条件解释清楚，复制优先，接收动作只供用户明确选择，不替用户连接真实外部工具。

- `server/ingest/pool.py`、`server/ingest/pool_sources.py`、`server/ingest/source_clues.py`。
- `server/api/v1/m3_router.py`。
- `server/plugins/manager.py`、`server/plugins/available/download_bridge/manifest.json`、`server/plugins/available/download_bridge/plugin.py`。
- `apps/web/src/api/averaV1.ts`、`apps/web/src/pages/RadarPage.tsx`、`apps/web/src/components/PoolHandoff.tsx`、`apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`。
- `apps/harmony/entry/src/main/ets/common/ApiClient.ets`、`apps/harmony/entry/src/main/ets/pages/SubscriptionPoolPage.ets`。
- `apps/mobile/lib/core/api_client.dart`、`apps/mobile/lib/core/models.dart`、`apps/mobile/lib/pages/discover_page.dart`。
- `tests/test_pool_sources.py`、`tests/test_download_bridge.py`。

### 05R4-N · 2026-12-15 19:19:59 · 交织叙事、正文衔接与可回读的两份稿件

视觉小说各写法共用连贯长篇和保稿路径，交织叙事、同幕对读、可选规划模型已在 NAS 生效并留存可退版本。指定历史稿 10 章对应，原三份未动。隔离接收端验证分工，真实小模型仍会输出缺字段的大纲，未用真实用户素材重写，未认定文笔达标。用户授权 Codex 暂代前端，Neon 待复核。

### 05R4-B · 追加普通搜索（开发整合）

- 用户要求能用演员＋片名精确找片，不自动调用 AI。范围包括联想、提交、明确开启 AI、可见库及多端一致性，进一步核对确认命中的是演员与系列名，不需要推测译名。普通模式提供逐词匹配依据，不做译名补查。保留手动拓宽及原有高级搜索。Codex 按授权暂代前端。

- `server/domains/query_builder.py`、`server/domains/search_stats_tier.py`、`server/domains/keyword.py`。
- `server/context.py`。
- `apps/web/src/components/overlays/GlobalOverlays.tsx`、`apps/web/src/components/layout/AppShell.tsx`、`apps/web/src/pages/AdvancedFilterPage.tsx`、`apps/web/src/design/shortcuts.ts`、`apps/web/src/api/client.ts`、`apps/web/src/types/amane.ts`、`apps/web/src/pages/LibraryPage.tsx`。
- `apps/harmony/entry/src/main/ets/pages/SearchPage.ets`、`apps/harmony/entry/src/main/ets/pages/search/SearchTypes.ets`。
- `apps/mobile/lib/pages/discover_page.dart`、`apps/mobile/lib/pages/library_page.dart`、`apps/mobile/lib/core/models.dart`、`apps/mobile/lib/core/api_client.dart`。
- `tests/test_keyword_search.py`。

### 05R4-B · 追加旧版检索对照、按描述找和 MCP 工作台

- 用户反馈自然语言慢、不理解描述及 MCP 混乱。核查 self-3.0.1.0 实际解析、否定、多实体、依据与排除分支。普通搜索、旧接口不新增外发，模型只在明确点击时处理本次输入。MCP 的开关、权限、设备和已有配置不变。

- `server/ai/search_and_curate.py`、`server/ai/natural_query.py`、`server/ai/intent.py`、`server/ai/retrieval.py`、`server/ai/llm_core.py`。
- `server/domains/library_traits.py`。
- `server/api/v1/m3_router.py`。
- `server/compat/m35_compat.py`。
- `apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`、`apps/web/src/pages/AdminConsolePage.tsx`。
- `tests/test_spoken_search.py`。

### 05R4-S · 2026-12-15 20:04:34 · 普通搜索、按描述找与三端选择

搜索已在 8780 交付并留存 05R4-S。当前近邻任务为小说单章换视角，MCP 工作台与待审池放在 B 一并交付。Codex 暂代前端，高额度 Neon 待复核。

### 05R4-W · 单章换视角

用户已验证新版文章，授权将同幕对读改成单章换视角。当前稿分章与影像时间为准，私有选择绑定该稿，不能依赖其他整本，原文和上一稿保留。先验证全书新写与已有旧稿，再以稀疏章号、邻章衔接、切回、无模型、失败和交叉账号验收。新增独立用户表，先对副本验证新旧程序回退。Codex 按用户安排兼前端，Neon 待复核。

- `server/ai/chapter_voice.py`、`server/ai/novel.py`、`server/ai/story_shelf.py`、`server/ai/story_jobs.py`、`server/ai/subtitles.py`。
- `server/compat/m35_compat.py`。
- `server/db/schema.py`。
- `apps/web/src/components/StoryReadings.tsx`、`apps/web/src/pages/StoryModePage.tsx`、`apps/web/src/api/client.ts`、`apps/web/src/types/amane.ts`。
- `apps/harmony/entry/src/main/ets/pages/StoryModePage.ets`、`apps/harmony/entry/src/main/ets/common/ChaptersApi.ets`。
- `apps/mobile/lib/pages/detail_page.dart`、`apps/mobile/lib/core/api_client.dart`。
- `tests/test_chapter_voice.py`、`tests/test_story_novel.py`。

### 05R4-W · IPZZ-003 生成自修复

追加用户实测的缺章、重号与单一讲述者。沿用已登记的小说生成与大纲源码，先按原片确认的两种章数还原，模型只补缺项，已有稿不可被半稿替换。

- `tests/test_novel_recovery.py`、`tests/test_novel_craft.py`。

### 05R4-W · 2026-12-15 20:38:44 · 原片分章、全书纠错和个人单章视角

单章换视角与分章自修已留存并更新 8780。当前稿沿用旧章数，仅主动新写长篇跟随剧情拆解。B 接续订阅池、接收器和 MCP。用户追问的硬件换挡并入 C，须实读旧版引擎实现并复核 768 维半精度数据。按用户安排 Codex 兼前端，Neon 额度恢复后待复核。

### 05R4-B · 连接外部 AI 与接收工具

独立显示 MCP 的实际连接地址、授权名称和使用状态，复用系统中的登录设备管理；授权管理只列当前管理员自己的非敏感摘要，由本人显式撤销，原访问权限不变。下载接收默认为关，保留复制，用独立本地接收程序验证交付和回执。

- `server/auth.py`。
- `server/api/v1/router.py`。
- `apps/web/src/components/admin/ExternalAccess.tsx`。
- `tests/test_owned_access.py`。

### 05R4-B · 新写长篇的原片依据与定题

用户复报刚写完的长篇书名和小标题脱节、正文漏情节。独立核对两稿、两版拆解及同源字幕，按原时间边界恢复写作输入，正文完成后再定题。只影响主动新写，禁止静默改稿、覆盖既有版本。随下一次可回退切换交付。

- `server/ai/novel.py`、`server/ai/subtitles.py`、`server/ai/novel_source.py`。
- `tests/test_novel_source.py`。

### 05R4-B · 自动补字幕复用正文实测

用户指出新片初筛即保存而手动才测正文。对照 self-3.0.1.0 字幕扩展，复用现有评分和来源优先策略，在单片、巡检和批处理连续验证入选正文。保留暂停恢复、人工指定与现有文件。先用隔离样本验证，禁止重跑真实字幕任务或重写已有字幕。

- `server/ai/subtitles.py`。
- `tests/test_subtitle_priority.py`、`tests/test_subtitle_resume.py`、`tests/test_auto_ingest_pipeline.py`。

### 05R4-Z · 2026-12-15 21:43:37 · 恢复原写法与原片上下文

原 05R4-B 中小说改进按用户修订独立为 Z，恢复旧版文风和四项润色原则，不强制照抄梗概。片库两稿不变，实际文笔未再付费试写。NAS 及双份离线成品留存，后续 B 继续下载、外接授权及自动补字幕。Neon 待复核。

### 05R4-V · 画面证据与设备实际能力

等待 B 切换时继续下一批，B 已打包路径和 5 份既存改动不碰。对照 self-3.0.1.0 的 SigLIP 2 软硬件选档、文本与图片输入及模型管理，让状态和真实执行一致。保留独立外接服务、离线降档、迁入索引和可见范围。按单张剧照的画面元素找，不用影片标签充数。不擅自为用户下载模型或批量重算。

- `server/ai/vision.py`、`server/ai/retrieval.py`、`server/ai/siglip_engine.py`、`server/ai/siglip_models.py`。
- `server/context.py`、`server/app.py`。
- `server/compat/m35_compat.py`。
- `server/domains/still_exploration.py`。
- `apps/web/src/components/overlays/ExploreStill.tsx`、`apps/web/src/components/admin/BatchAiBackfillPanels.tsx`、`apps/web/src/components/admin/VisionEngine.tsx`、`apps/web/src/api/visionEngine.ts`。
- `apps/harmony/entry/src/main/ets/pages/SettingsAiPage.ets`。
- `apps/mobile/lib/pages/tools_settings_pages.dart`、`apps/mobile/lib/widgets/vision_engine.dart`。
- `tests/test_siglip_engine.py`、`tests/test_still_exploration.py`。
- `pyproject.toml`。

### 05R4-V · 旧图对应

旧迁入索引以剧照标识保存，当前片库以实际路径引用。增补只读定位与分批比对，仅在同片中有唯一对应时使用，不改旧索引、不读云盘、不混模型。

- `server/ai/still_index.py`。

### 剧照识别 V · 历史回归数据

旧断言给两部片塞进了目录中不存在的图。增加失效引用拒绝验证，再把同样的两张图挂回当前剧照清单，原向量命中与相似分数断言照跑。

- `tests/test_m351_audit_remediation.py`。

### 剧照识别 V · 外接视觉服务用例

原外接模型用纯色 WebP 当成功样本，实际会命中产品已有占位图保护。先断言占位图不会再外发，再用有纹理的图片保持原外接召回和分数断言。

- `tests/test_m3_ai_caretaker_eco.py`。

### 剧照识别 V · 详情到画廊

实测详情「找相似」发送 view 与所选剧照，画廊只认 tab 且未接收目标。兼容既有入口，空结果与网络失败区分，继续沿用原画廊与弹窗。

- `apps/web/src/pages/DiscoverPage.tsx`。

### 新片字幕 · 原生中文说明

观察新片任务发现，原生中文本身按既定规则免查字幕，但此前仍记成候选分不够。更正后续批次的阶段记录，保持外语片、已有字幕和既往任务不变。

- `server/ingest/pipeline.py`。
- `tests/test_native_subtitle_stage.py`。

### 05R4 V · 演员剧照墙 05.04 与 05.05

剧照优先取已有作品动态，分散轮播，同一时刻限制可见动图；静态偏好、减少动态、高光和首页一次播放保持。男演员隐藏写真与衣橱入口，不删除旧内容。网页、鸿蒙和 Flutter 同步。动态肖像分批查找、独立预热管理及观影记忆另批继续。

- `apps/web/src/pages/ActorDetailPage.tsx`、`apps/web/src/components/ActorMotion.ts`。
- `apps/harmony/entry/src/main/ets/ext/actors/ActorDetailPage.ets`。
- `apps/mobile/lib/pages/actors_page.dart`、`apps/mobile/lib/widgets/still_motion.dart`。
- `server/domains/discovery.py`。
- `server/media/scene_art.py`。
- `tests/test_scene_art.py`。
- `apps/mobile/test/actor_motion_test.dart`。

### 05R4-B · 2026-12-15 23:44:53 · 先核对字幕正文，分清订阅来源、交付与外部授权

订阅来源、交付和授权分开，自动寻字按正文挑选。下载桥需自备接收端，未向真实网盘发任务。两份新库保持用户配置，两处媒体挂载仍可写。Neon 额度期内由 Codex 代办、独立实测，待交叉复核。下一批核对本机视觉换挡、按图找图和剧照墙。

### 05R4-V · 补核旧接口与字幕语言

上一批独立归档后续接。所有剧照查找入口使用同一可见库范围。已核对正文的字幕保留其明确语言，默认语言只填补未知值。

- `server/api/v1/m3_router.py`。
- `server/ai/subtitles.py`。
- `tests/test_subtitle_priority.py`。

### 05R4 · 前端交接变更（用户 2026-12-16 00:00 香港）

以本次明确修订为准。主用户已切到高额度订阅，约 01:19 起检查当前登录的 Neon，恢复后由同一位前端主责接手正常前端实作及额外体验工作。保留 `docs/DESIGN_UX_REVIEW.md` 的场景、隔离、对照与反证要求，不再并用两个 Gemini，不切其他登录、API 或额外点数。每项只用必要脱敏样本或独立源码副本，业务前端和只读复核分开，Codex 负责后端、整合、真实运行与复核。优先接续关注后的行动、网盘中断、片源添加与本地保存、挑片跨页、记录重回原版、共享设备等已登记难题。无实测不记通过。

### 05R4-V · 切换中断处理

首轮旧版退出期间正在网盘巡检，收到停止信号后仍提交了巡检记录，50 秒后被强停，保护检查已回退。补齐停止信号传递、未完成目录不推进、已发现条目可接续、不得误报缺失的回归。原巡检频率、挂载配置、写回权限不变。

- `server/providers/local_dir.py`。
- `tests/test_watch_shutdown.py`。

### 05R4-V · 2026-12-16 00:43:46 · 恢复本地语义换挡，让找相似、沿图探索和演员墙使用正在看的画面

视觉换挡与按当前画面探索已留存。三端包已保留，移动端没有真机安装。由 Codex 代办，待 Neon 复核。后续核对肖像预热、手选与收藏。

### 05R4-C · 预热与肖像制作

按问题汇总 05.03、05.04 处理。先复现后台只处理高频演员、慢盘卡在少数作品及单次提示消失，再做可离开、可恢复的肖像选择，手选和原图优先，统一查看和暂停预热。Codex 开发后端与验收；前端由当前登录的高额度 Neon 恢复后在隔离副本实作，按同一账号接续原额外体验巡检。分类与播放参数维持现状。

- `server/domains/discovery.py`、`server/domains/actor_warmup.py`、`server/domains/creator_visuals.py`。
- `server/media/live_portrait.py`。
- `server/app.py`、`server/context.py`。
- `server/compat/m35_compat.py`。
- `server/ai/vision.py`。
- `apps/web/src/components/admin/WarmupPanel.tsx`、`apps/web/src/pages/AdminConsolePage.tsx`、`apps/web/src/pages/ActorDetailPage.tsx`、`apps/web/src/api/warmup.ts`。
- `apps/mobile/lib/pages/actors_page.dart`。
- `apps/harmony/entry/src/main/ets/ext/actors/ActorDetailPage.ets`。
- `tests/test_actor_warmup.py`。
- `server/ingest/pipeline.py`。

### 05R4-F 候选 · 07.05

在 C 的前端交接准备期间，先于只含已提交源码的临时副本核对章节、片段收藏及还原。旧 self 的 PlayerView.snapFrame 与 highlights/server_ext.py 已实读。延续截帧用途，复用现有片段精选和个人记录，区分版本，不代用户裁剪或收藏整部，不改播放内核。待 C 留存后单独集成与验收。

- `server/db/schema.py`、`server/db/backup.py`。
- `server/api/v1/personal_memory.py`。
- `server/domains/personal_memory.py`。
- `server/ai/search_and_curate.py`。
- `tests/test_saved_ranges.py`。

### 05R4-D 候选 · 08.01 分集

以旧 self 246cb61 的 common/Parts.ets、pages/DetailPage.ets 与现有 canonical.py、quality.py 为基线。先在隔离源码验证相同可见作品的分集展示、历史、标注与权限，保留原文件标识、播放参数、洗版算法与数据。单独批次集成。

- `server/domains/source_parts.py`、`server/domains/playback_history.py`、`server/domains/media_experience.py`。
- `server/compat/router.py`。
- `server/api/v1/router.py`。
- `tests/test_source_parts.py`。

### 单账号前端工作登记 · 首轮实测

- 05R4-C｜原演员详情短提示及作品初载，管理台缺少统一入口｜actor-web、warm-admin、actor-harmony、actor-flutter｜慢盘一轮没找到就结束，未显示中间进度，保留手选与原头像。后端独立 EXE 用 13 部无脸测试视频，在检查 2 部后暂停，退出、重开、继续，到 13 部 62 帧。高额度账号实际可用后按文件分别实作。Codex 复测。
- 05R4-V｜沿图探索、演员墙动效和肖像可用性｜vision-review｜已留存的宽窄屏动图上限及关闭回退实测，移动真机待验。独立复核，不让评审方签自己的补丁。
- P03/P04 · 05R4-V｜演员或关键词关注后的下一步｜radar-ux01｜新建未查、部分成功和失败文案重复，动作范围不同。保存后观察到单次提交，服务独立调度。首轮只给脱敏现象，保留自动访问时机。
- D01/D02 · 05R4-V｜截帧、片段、章节｜memory-ux01｜1380 宽“截动图”中藏有“存入高光墙”。390 宽首次点击被章节抽屉拦截，收起后实测能展开。章节没有独立收藏。保留 S 键、原来所有截取用途与播放内核，分开做体验复核和正式开发。
- 08.01｜对应作品里分段与整片的区别｜旧 common/Parts、详情、当前合成多剪辑与可见权限｜隔离候选以文件名判断，保留单片历史，固定分段序。真实片库只读汇总发现段号也会出现在片名中间，已追加正反例，不能只核对末尾编号。仍需跨端实测与旧数据复核，无用户数据写入。

### 05R4-C · 手持端管理员入口

沿用设备现有设置和权限，演员任务管理不要求用户另外打开浏览器。现有引擎入口和策略不动。当前登录单账号高额度 Neon 负责在隔离副本实作，Codex 核查差异与签名构建。不安装真机。

- `apps/mobile/lib/widgets/media_warmup.dart`、`apps/mobile/lib/pages/tools_settings_pages.dart`。
- `apps/harmony/entry/src/main/ets/pages/SettingsAiPage.ets`、`apps/harmony/entry/src/main/ets/pages/MediaWarmup.ets`。

### 05R4-O 候选 · 08.06 保存到本地及管理

开发批次继续，已完整重读 DESIGN_STRM S01–S04、T01–T08 及旧 self 246cb61 IngestCard、Downloader、DetailPage、server_ext、ingest_worker 的对应入口和上下游。旧任务中断复核到此前 14:55:02 站点规则换版漏查本地复制，14:55:03 任务转暂停。只读核对旧目标下两种任务目录均不存在，不代用户启动。后续交付沿用切换前单查所有复制中的任务，补明确暂停、可校验的挂载分块续传、受限容量清理、按演员筛选与明确版本的批量保存。先在临时源码与非用户合成样本验证，不改变观看和收藏行为。

- `server/ingest/local_copies.py`、`server/ingest/copy_files.py`、`server/ingest/copy_queue.py`。
- `server/api/v1/local_copies.py`。
- `tests/test_copy_queue.py`。

### 05R4-C · 移动端异步和兼容回归（开发整合）

接续同批登记。Neon 交回网页工作台和演员三端候选。保留旧版同步服务的用户主动生成、减弱动画、切账号与换演员防串页断言，在移动端另验异步任务页、五类开关和断网回退。只用合成样本，不安装到设备。

- `apps/mobile/test/actor_task_test.dart`、`apps/mobile/test/warmup_board_test.dart`。

### 05R4-F · 私人回看，前端候选与体验复核

按 07.05 用户反馈及 D01/D02 原体验复核，单账号高额度 Neon 在独立干净副本提交前端候选，Codex 主线整合复验。先保存明确的章节和时间段，区分版本，保留一键截帧、GIF 制作和原有快捷入口。只增控制与服务调用，不动解码、代理、探测、播放参数、进度策略。沿用片段精选和个人记录，不在 C 成品里提前写入。未提交的网页实验保留。

- `apps/web/src/api/personalMemory.ts`。
- `apps/web/src/components/PersonalMemory.tsx`。
- `apps/web/src/pages/DetailPage.tsx`、`apps/web/src/pages/PlayerPage.tsx`、`apps/web/src/pages/MinePage.tsx`。
- `apps/mobile/lib/pages/my_memories_page.dart`、`apps/mobile/lib/pages/collections_tier_stats_pages.dart`、`apps/mobile/lib/pages/player_page.dart`、`apps/mobile/lib/pages/detail_page.dart`。
- `apps/mobile/lib/widgets/saved_range.dart`。
- `apps/harmony/entry/src/main/ets/pages/MyMemoriesPage.ets`、`apps/harmony/entry/src/main/ets/pages/DetailPage.ets`。
- `apps/harmony/entry/src/main/ets/view/PlotChaptersBlock.ets`、`apps/harmony/entry/src/main/ets/view/PlayerChrome.ets`、`apps/harmony/entry/src/main/ets/view/PlayerView.ets`。
- `apps/harmony/entry/src/main/ets/common/SavedRange.ets`。

- 05R4-C 候选｜P08 · strm-ux01｜Windows 留存便携环境的隔离副本启动正式网页，使用本机合成 STRM。三个页面与换行、等长更换、原子替换、空白恢复之前均未请求远端视频，拖动约 8 秒后恢复能继续，等待时仍显示旧时刻。再打开时模拟远端限流，仅收 1 次请求。未在任何用户链接测试。单独核对挂载中断，保留旧选项，不能让浏览器显示未经证实的限流原因。
- P03/P04｜radar-ux01 已收，Neon 建议分开未检查、部分失败、已保存、正在检查，说明更新全部或单人。Codex 认可区分，但未主动发布“已排队”或估算延误来自哪一步。需复核聚合计数以及旧版别名同步和单人更新的行为。

### 05R4-C · 2026-12-16 02:36:19 · 演员肖像持续选取与预热管理

05R4-C 已在 NAS 切换并留存。演员动态肖像后台分批执行，预热管理可单独控制五项。新旧版双向启动通过，安卓与鸿蒙包未真机安装。接续 07.05 章节与片段回看，再做分集、STRM、本地保存及发现。

按用户修订，由本用户高额度 Neon 兼前端实现和独立体验巡检，两个用途分开发起。已收 portrait-web2、actor-harmony、actor-flutter、warm-admin、warm-harmony、warm-flutter。初稿回执过滤后不作为交付依据。Codex 接纳分开手动与自动，补齐切身份、跨页、断网和乱序响应的行为并复验。桌面应用更新期间中断的 vision-review 没有收到回执，不作同意。memory-ux01 提议保留快捷键并明确存片段、按版本收藏，纳入 F。strm-ux01 指出定位时的老进度误导，D 核对目标反馈、恢复与中断，保留原手动路线和进度策略。

### 05R4-F · 版本与收藏控制实测

前端已交回网页共享层、详情页、播放器、片段精选和 Flutter 候选。单独追加现有移动端测试，核对单版本原秒、手选多版本、慢响应、离开与账户变化、字幕重拆后的找回、重复与错误反馈，不改播放器内核。现有合成双剪辑按显示顺序与源标识交叉验证，已有回看入口保留，旧版未绑定记录不得默认选一。

- `apps/mobile/test/chapter_target_test.dart`、`apps/mobile/test/my_memories_test.dart`、`apps/mobile/test/saved_range_test.dart`。

### 05R4-D · 08.01 08.04 分段和不同剪辑在浏览与回看时的区分

接前端隔离候选。当前用户高额度 Neon 顺次处理 parts-web、parts-flutter、parts-harmony。按服务端过滤后附加的段号及名称正常展示，保留原文件、清单、播放和续看。暂不加自动连播。P08 实测后复核。Codex 负责服务端、回归及整合。F 独立留存前不将 D 合入。F 手持端清单验证沿用现有用例并预留专用回归文件。

- `apps/web/src/types/amane.ts`、`apps/web/src/pages/DetailPage.tsx`、`apps/web/src/pages/PlayerPage.tsx`。
- `apps/mobile/lib/core/models.dart`、`apps/mobile/lib/pages/detail_page.dart`、`apps/mobile/lib/pages/player_page.dart`、`apps/mobile/lib/widgets/saved_range.dart`。
- `apps/harmony/entry/src/main/ets/common/Types.ets`、`apps/harmony/entry/src/main/ets/common/Safe.ets`、`apps/harmony/entry/src/main/ets/pages/DetailPage.ets`、`apps/harmony/entry/src/main/ets/view/PlayerView.ets`。
- F `apps/mobile/test/saved_playlists_test.dart`。

### 05R4-D · A01/S01 与 P08 补证

沿原入口选文件夹。便携环境模拟挂载目录，手填含 CloudDrive2 的测试盘符路径被传成物理盘，系统在后台首扫。测试中 STRM 已识别，未触网。检查自动判断、低频与仅含本地占位文件选项及实际回执，留住全局停扫、只读和原有迁入行为。P08 直链在外部限流时一次即停，恢复时须分别显示正在定位的时刻和确实播放过的时刻。手持端未发现同类管理片源新增入口，不扩张管理员权限。Neon 接续 sources-ux01 及隔离实现。

- `apps/web/src/components/admin/CategorySourceConfigPanel.tsx`、`apps/web/src/components/admin/MigrationWizardPanel.tsx`、`apps/web/src/api/averaV1.ts`。
- `server/api/v1/router.py`、`tests/test_source_parts.py`、`tests/test_source_location.py`。

### 05R4-F · 2026-12-16 03:10:55 · 按原版收藏章节与片段、回看及找回

05R4-F 个人片段与章节已在 NAS 启用并留存。已有跨端包，真机实测未做。接续 08.01、08.04 分段和占位文件，再处理本地保存与发现。

Neon 已交回 memory-detail、memory-player、memory-mine、memory-flutter、memory-harmony、memory-playlists。采纳按版记录及就近选择，Codex 接入校验，补齐错误回执、断网、重复与窄屏验证。实测新入库的版本会暂时无时长，后续分段批次不能因缺少时长藏掉仍在线的文件。

### 05R4-D · 分段展示一致性与对账

新旧服务混用时仍以相同的实际文件 ID 对齐两页。由服务端统一给同一段的多份文件标记，网页只合并来自不同接口的同一份资料和兼容旧服务，不重复合成段数。普通剪辑和同段不同画质保持原可用入口。继续以自建试映素材核对起点和画面。

- `apps/web/src/adapters/sourceDisplay.ts`、`apps/web/src/adapters/sourceDisplay.js`、`apps/web/src/adapters/sourceDisplay.d.ts`、`apps/web/src/adapters/sourceEdition.ts`，按实际存在或新增项登记。
- `apps/mobile/test/parts_test.dart`。

### 05R4-O · 本地副本与批量管理入口（开发登记）

独立试映旧流程从文件页进入，管理面板在「洗版清理」内部，未设置目标时整个入口消失。按 08.06 和 B02/S03，保留单版确认和老入口，增加明确的目标选择、可处理总数、暂停与继续、按人或片预览，用户确认以后才发任务。手机设备下载、保存到服务端和收藏分开。先由已登录的高额度 Neon 单账号走查，再在脱敏副本中按端实现，Codex 核查传输、权限、删临时件与最终成品。不会启动旧任务、改用户目录授权或安装移动客户端。

- `apps/web/src/api/localCopies.ts`、`apps/web/src/components/LocalCopies.tsx`、`apps/web/src/components/admin/LocalCopyManager.tsx`、`apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`、`apps/web/src/pages/AdminConsolePage.tsx`、`apps/web/src/pages/DetailPage.tsx`。
- `apps/mobile/lib/widgets/local_copies.dart`、`apps/mobile/lib/pages/detail_page.dart`、`apps/mobile/lib/pages/tools_settings_pages.dart`、`apps/mobile/test/local_copies_test.dart`。
- `apps/harmony/entry/src/main/ets/pages/LocalCopies.ets`、`apps/harmony/entry/src/main/ets/pages/DetailPage.ets`、`apps/harmony/entry/src/main/ets/pages/SettingsAiPage.ets`。按需以已有设置管理区为准，不动旧版私有队列。
- `tests/test_copy_queue.py`、`tests/test_copy_delivery.py`。

### 05R4-D · 快速进出详情时的图片读取

Windows 实际试映库反复在播放器与片库间切换，记录到一次缩略图请求返回 500。同一张初访图片会被多处请求，临时文件名固定。先用并发生成和故障写入的独立用例验证，再在同批保护首访、浏览和临时文件清理，图片格式、版本号、画质和已存在的文件不变。

- `server/media/thumbs.py`、`tests/test_thumb_concurrency.py`，沿用 `server/api/v1/router.py` 的图片路由。

### 05R4-D · 目录位置交互共用

Neon 已交回两处新增面板。共同采用单次自动、本地、网盘三个选项，保留原专属 STRM 主动首扫。原型里同一段位置判断和文案重复两份，收为 `apps/web/src/components/admin/SourceLocation.tsx`。改用应用真实的账号与服务标识，保留操作回执，各端不探测视频。

### 05R4-D · 2026-12-16 04:00:52 · 同片分段、目录位置与网盘重试

同片分段、目录位置、缓存与播放重试已在 NAS 生效并备份。实际影片只查分段，播放恢复和目录操作在隔离副本验证。下一批继续本地保存、暂停和按演员选择。

Neon 高额度单账号交付 parts-web、parts-flutter、parts-harmony、buffer-web 与 sources-web，另有 strm-ux01、sources-ux01。整合保留旧端分段回退并修正重试时的进度提交，未更换播放器。

### 05R4-R · 追更、到片前资料与原文件关联候选

- 05R4-O 在独立验收。下一批按反馈 02.01 余项与体验复审 P03/P04，保留候选、清单、原有影片卡和追更的授权范围。追更从未检、已有部分结果和完全失败需区分，检查作用范围如实呈现，先公开已保存状态。查清外部别名同步耗时，再决定如何分离。无片源的意向资料独立展示，优先沿用现有刮削、嗅探和人工定位文件路径，不增加未同意的外部自动发送、下载或文件移动。
- 独立前端候选 `apps/web/src/pages/RadarPage.tsx`，限 P03/P04 提示、更新状态和复访。后端入口候选 `server/ai/search_and_curate.py`、`server/api/v1/m3_router.py`，后续沿实际授权与旧路径追踪再登记。

### 05R4-O · 分批提交与手工文件归属

- 在独立候选 o1 完成双端实测和回退演练后，复核发现 `server/domains/source_assignment.py` 的原保护只涵盖已进入执行队列的保存，没覆盖新增的分批等候。补入同一保护并用 `tests/test_copy_queue.py` 做真实接口冲突测试。o1 不在 8780 生效，经新候选再次验证后再交付。
- P03/P04、02.01 的后端补充 `tests/test_radar_delivery_aliases.py`。独立复现延迟 2.4 秒的别名服务让保存等了 2.59 秒，独立改后同条件 0.14 秒，本地名先到，约 2.59 秒后补齐。

### 05R4-R · 手持端追更同步和挑片复审

- `apps/mobile/lib/pages/discover_page.dart`、`apps/mobile/test/radar_presentation_test.dart`、`apps/harmony/entry/src/main/ets/pages/RadarPage.ets`、`server/compat/m35_compat.py`、`tests/test_radar_delivery_aliases.py`。移动端发现里因为把名字数组当成对象数组会看不到关注。先核对真实响应，保留原订阅池和处理入口，复用服务端订阅列表。主线回归。
- C01/C02 在交付候选上 30 选四，后台、两次详情和刷新后 4/4，窄版无横向溢出。定位器自动滚动与固定顶栏的冲突并未在鼠标逐次命中和页面移动后再次发生。交 Neon 复审，避免为单一自动化问题多加一条栏。

### 05R4-O · 2026-12-16 04:41:31 · 批量本地保存与断点核验

本地保存现可按人批量选择、暂停和核验续传。独立 Windows、NAS 试映并退回，8780 与公网核实，旧任务仍暂停。未连接私人云服务、未装手机。

当前高额度单账号 Neon 处理 copies-ux01、copies-web、copies-flutter 和 copies-harmony；采用单项和批量共存、可验证暂停、清除需确认。Codex 核对实际字段、同组连续分段、大队列及写入边界。C01/C02 再测 390px 纯触摸，选四后刷新仍在，手动留到稍后再看后清空不牵连它，正片画面就地查看。choose-ux01 提及遮挡，实际鼠标与触摸都可命中，保留原布局。

### 05R4-R · 追更复访

- radar-web 第一轮在真实 API 与隔离样本上 390×844 有效宽度 390。一次关键词保存只有保存请求，刷新后 1 条且未发检查。实际却在吐司、确认卡、操作和条件卡中反复说等待；有失败时同一个「增量更新全部」占了多处。1398 宽下两块诊断展开且按钮重复，首张作品在 730px 以下。交同账号 Neon 收窄说明并保留原动作。当前没有手持端真机授权或截屏证据。
- 线上只读核对五个关注含一个旧路径，旧条目也要保留最近检查时间与新增说明。继续共用两套列表的记录，取消后不显示迟到结果。

### 05R4-T · 02.01 提前看订阅资料（接续）

- 实看 8780 现有 305 条追更记录，标题、封面与片长都有，297 条有样片剧照，只有 5 条有标签，66 条与已有资料同号。这些数会随刷新变化，不等于缺片数。旧 self 246cb61 的 radar/server_ext.py:409,618,692,703,857 与 RadarPage.ets 先聚合，再补前排缺图，片库独立。沿用原服务，只在已允许的追更中多保留已有回复和真实缓存，另提供明确单条补资料。按用户展示、隐藏私密、不插空片、不重复动态、不启动下载、收费翻译或新外站轮询。人工指定需确认，复用原逻辑和撤销。
- 暂登记后端 `server/ai/search_and_curate.py`、`server/domains/radar_shelf.py`、`server/domains/source_assignment.py`、`server/api/v1/m3_router.py`、`tests/test_radar_shelf.py`；Web `apps/web/src/pages/{LibraryPage,RadarPage}.tsx`、`apps/web/src/components/{RadarShelf,SourceFinder}.tsx`、`apps/web/src/api/radarShelf.ts`。高额度当前用户单账号 Neon 在独立副本做 T 入口与交互，先核对现有操作，再逐端复核；R 仍独立交付，后续 T 视实测收口。

### 05R4-T · 共用解析

- 补登记 `server/scraper/adapters.py`。实际 AVBase 作品页已有演员、系列、剧情解析，追更表曾仅读数量。把响应解析从请求方法中分出来，既有来源优先级、单源调用、跳转规则及付费条件都不变。不同番号不合并资料，权限和已忽略项必须以当前登录状态重新检查。

### 05R4-T · 单片补资料与私密性

- 补登记 `server/scraper/engine.py`。手动补资料不应先把服务端原始回复写入公共缓存，尤其是错误番号或检查期间取消的关注。为已有请求增加控制回写的选项，原先入库和其他用途默认不变。隔离验证包含跨账户、私密分组、错误番号和写入过程中归属改变。

### 05R4-R · 窄屏再核对

- radar-compact 收回后，桌面相同失败背景首张作品上移约 340 像素。390px 下后续主动试用两列，关键词会只剩一个字。上一候选 r1 不切换服务。调整名称、类型、范围层级并检查 320–430 和重复保存。

### 05R4-T · 入口和双端复核

- 增补 `apps/web/src/App.tsx`、`apps/web/src/components/Arrivals.tsx`、`apps/mobile/lib/pages/discover_page.dart`、`apps/mobile/lib/widgets/radar_shelf.dart`、`apps/mobile/test/radar_shelf_test.dart`、`apps/harmony/entry/src/main/ets/pages/RadarPage.ets` 和同目录 `RadarShelf.ets`。shelf-ux01 建议从关注到有文件后直达同一部。采用资料独立、从对应动态和雷达导航、文件到达后按版本查看。保留已满意的片库、播放、动态、原有「仅资料」筛选与可用入口；不采用自行调整全局片库默认条件的部分。

### 05R4-R · 2026-12-16 05:16:36 · 关注先保存，能看懂每次检查的结果与范围

NAS 8780 已运行追更修订，局域网和公网 20/0，新旧成品与冷备核过。单项失败不改另外五项。移动端签名留存，未装机。下一批 T 订阅资料。

单账号 Neon 交回 radar-ux01、radar-web、radar-compact、radar-flutter 与 radar-harmony。采纳分项结果和折叠诊断，Codex 补查避免误称已排队，验证较窄两列、持久化和更新范围。

### 05R4-T · 真实交互复查

- 在便携独立库导入两段合成影片和 36 条订阅，浏览分页未增条目。一次确认才增加一部。文件页撤销后，文件主键、归属和内容均还原。390px 上封面失败留了近半屏，搜索同时出现三处清除，剧情被操作分隔挤到下方。Web 交回单账号 Neon 再压缩。Flutter 实测已移出订阅仍能补资料，反馈也会被上滚遮住，已调整并加回归。新增按空格分词、无连字号番号查询与晚到结果检查。

### 05R4-G · 共用创作者资料与可信图片

- 先对用户 03.01、03.03、03.04 在旧路径重放，范围包括 `server/domains/{creators.py,creator_visuals.py,creator_enrichment.py,cn_creators_seed.json}`、`server/providers/local_dir.py`、`server/api/v1/{m3_router.py,creators_router.py}`、`tests/test_creator_profiles.py` 与创作者已有相关测试。核查匹配、个人或插件补录、代表作、自动关联和跨库权限。老缓存保留、来源不明不拿来认人。不向外发媒体、人脸或私有记录。仅从创作者处收起嗅探，保留以前保存的内容、接口和追更习惯。
- 前端暂登记 `apps/web/src/components/media/{CreatorDiscoverView,CreatorWallView}.tsx`、`apps/web/src/pages/DiscoverPage.tsx`、`apps/mobile/lib/pages/creators_page.dart`、`apps/mobile/test/creator_cards_test.dart`、`apps/harmony/entry/src/main/ets/pages/CreatorsPage.ets`。当前用户单账号 Neon 顺次做前端独立评估与局部补丁。Codex 整合，与 T 分批交付。

### 05R4-G · 资料契约和旧路径对照

- 复现站外列表来源重复、资料页保留空图及单头像，个人动作与来源分散。另登记 `apps/web/src/api/averaV1.ts` 的 CreatorV1 只读扩展和 `server/domains/creator_profiles.py`。原始字段保留编辑用途，显示层按已确认资料合并。其他演员页、厂牌、影片级搜链与下载不在本次取缔范围。

05R4-G 补登记　开发整合兼后端。`server/api/v1/creators_router.py` 为片库墙增加按有片源筛选，沿用现有管理列表和旧客户端默认值。发现、片库和资料视图都要处理私密分组与无权限边界。

### 05R4-T · 2026-12-16 05:52:36 · 订阅资料与片源归属

已备份切换，内网和公网同版。保留 Windows、NAS、Android、HarmonyOS 成品和 14 张隔离实测图，未装真机。旧资料不在后台整批补抓。

Neon 本机单账号独立意见 shelf-ux01、shelf-entry，实作 shelf-web、shelf-compact、shelf-flutter、shelf-harmony。整合时采用四区、轻量入口，实际窄屏试用后压缩占位；不增加浏览写入和自动补抓。

05R4-G 补登记　实际样片能识别账号，但离线资料解析又把文件名前缀当人名加回。补齐 `server/domains/creator_enrichment.py`、`server/domains/local_metadata.py` 的同一归属判断，验证重扫、手工与锁定档案。

05R4-E 登记　开发整合，主责后端。按 03.06 整改现有热门短剧，公开榜单、个人来源、追更、规则修复保留，用户从本地作品观看。`server/ingest/{drama_catalog,short_dramas,drama_tracker,drama_library}.py`、`server/api/v1/short_dramas.py`、`server/media/classifier.py`、`server/providers/local_dir.py`、`server/plugins/site_adapters.py`、`server/plugins/site_defaults.json`、`tests/test_*drama*.py`，Web `components/media/{DramaCatalog,ShortDramaView,DramaLibrary}.tsx`、`pages/DiscoverPage.tsx`、`components/admin/CategorySourceConfigPanel.tsx`，移动 `lib/pages/{short_drama_page,drama_catalog,drama_library}.dart`、对应测试与 Harmony `pages/{ShortDramaPage,DramaCatalog,DramaLibrary}.ets`。按用户最新分工由当前单一 Neon 做前端主责与体验预审、Codex 核对旧入口和实际数据后整合，不动播放内核、下载通道或真实目录。

05R4-E 补登记　封面按来源与剧目放入服务端已有图片目录，限容量和并发，不保留采集时的外站临时地址。涉及 `server/context.py`、`server/ingest/drama_art.py`、`tests/test_drama_art.py`。

05R4-E 补登记　`server/plugins/site_rules.py` 的来源更新预览明确列出图源域名变更，沿用现有确认和回退。

### 05R4-G · 2026-12-16 06:27:36 · 站外和片库共用创作者资料，文件夹和账号有据可认

网黄档案、片源范围和图片归属已在 NAS 8780 更新，内外入口通过，回退点可用。手机包已留存，真机待验。

单一登录 Neon 独立复核 creator-ux01 和实作 creator-discover、creator-wall、creator-flutter、creator-harmony。保留拼图，避免“仅本地”混淆，改用“内置资料”。整合时补回厂牌与其他类别入口，增加权限、冲突与实际重扫验证。

05R4-K 登记　按 07.02、07.05 与 D01/D02 反查。基线已复现搜索旧台词时，命中文本与下方两个最近回看按钮分属不同剪辑，同一片段在多清单又挤掉了其余结果。范围 `server/domains/personal_memory.py`、`tests/test_personal_memory.py`、`tests/test_memory_recall.py`，Web `pages/MinePage.tsx`、`components/PersonalMemory.tsx`、对应记忆类型、`components/media/DramaCatalog.tsx`（补展开态 320 像素宽度的完整来源进度），移动端与鸿蒙对应已有记忆入口按需另登。保留原片单和逐项编辑/删除，保留原播放决策，评价不绑定假时点，不增遥测，不重开弹幕。高额度单一 Neon 负责前端。E 正在倒换演练，K 在独立最小副本上准备。

05R4-K 补登记　Web 记忆类型 `api/personalMemory.ts`。手机已存在「我的观影记录」，对应 `apps/mobile/lib/pages/my_memories_page.dart`、`apps/mobile/test/my_memories_test.dart` 和 `apps/harmony/entry/src/main/ets/pages/MyMemoriesPage.ets` 一并对照，保留既有展开和逐项回看。

### 05R4-E · 2026-12-16 07:18:46 · 热门短剧先看进度和本地缺集，点开播放自己选的版本

热门短剧和本地分集在 NAS 8780 已更新，87 条核对，55 张公开海报已补。内外入口通过，回退点已验，手机留包未上机。

单一高额度 Neon 负责 serial-ux02 复核及 serial-web-main、serial-web-feeds、serial-flutter、serial-harmony、serial-polish。采纳站点资料与本地分开展示。整合时增加逐季核对、合集标识与显式文件键回看，保留缺目录的管理指引，图片不参与分集匹配。

### 05R4-K · 2026-12-16 07:57:59 · 从评分和保存的原话找回正确剪辑

观影记录在 NAS 8780 和公网已核对，05R4-K 留存可恢复成品。22 项网页反馈与六项补充的本机对照页已逐链接、逐图复核。个人账号在真机上的表现、外部真实接收工具与新稿文笔均未代替用户签收。

使用已登录高额度 Neon 一个账号，额外付费关闭。revisit-web、revisit-flutter、revisit-harmony 负责界面，recall-lan-ux 反馈两个反例，revisit-harmony-stale 和 revisit-flutter-stale 分别回交修订。主线保留证据直达和原排序，去掉误挡局域网的浏览器判断及同时间猜测。部分删除、全删、跨端改分改归属均复核。部署后纯净及本机版本前端产物分开比对，最终源码补充限手机端与测试。E01–E03 仅共享浏览器退出与切号有直接实测，设备锁屏、系统任务预览、耳机事件未验。

后续同步　`apps/desktop` 当前 Tauri 外壳、已校验网页快照及上版经核对的本机播放库，打包完成后在隔离的本机服务验证。只使用独立样例和本机临时副本，不改播放器参数、不切换 NAS、不部署到个人真机。

### 05R4-K 客户端补齐 · 2026-12-16 08:13 登记

开发整合，单一高额度 Neon 负责移动端页面，Codex 复验与接入。「我的」从评分直达记录，保留现有筛选、浏览和个人数据。负责 `apps/mobile/lib/pages/{profile_page,library_page,my_memories_page,my_ratings_page}.dart`、`apps/mobile/test/{profile_ratings,my_memories}_test.dart`、`apps/harmony/entry/src/main/ets/pages/{MyContentPage,MyMemoriesPage,UserRatingsPage}.ets` 和对应的 `main_pages.json` 页面注册。仅隔离自建样例与临时模拟器，Android 实测视频画面报错先排查，不改冻结播放参数。已在开发交接持有整合、8780 及模拟器资源。

客户端补齐 · 追加注册　对照网页「我的评分」实测后，手机海报角标仅有“常看”等描述，评分页看不见具体星数。仅本批新增页面开启个人星级，调整 `apps/mobile/lib/widgets/poster_card.dart` 与 `apps/harmony/entry/src/main/ets/view/PosterCard.ets` 的可选显示，默认行为保持不变。

05R4-P 接单登记　2026-12-16 08:53。新增四项。K-客户端仍按前序独立收口。下一批优先处理昨晚国产片的域名误认、资料空白和网盘无图，核对纯文字小说导出与人设衣橱取错人的原因，插件按用途管理并兼顾自定义扩展。主线先只读核对 NAS 数据与旧 self 源码。整合沿用当前验收与构建资源，前端由当前高额度 Neon 在脱敏隔离副本顺次处理，Codex 负责服务端、联调、保留用户数据和回退。初登 server/media/cn_parser.py、server/domains/creator*.py、server/providers/local_dir.py、server/ai/{subtitles,vision}.py、server/plugins/manager.py、相关测试、网页创作者、插件和故事组件。具体路径按实查补充。保持已有影片、历史定位、手选资料与演员图库、用户授权及安装映射。

K 客户端 · E01 追加　鸿蒙隔离机从设置切号成功后，系统返回能退到旧账号的会话列表与前一页的观看计数，底栏继承了旧滚动状态。登记 SettingsConnectionPage.ets、AccountProfilePage.ets、Index.ets 以及必要的 Store.ets、PageCache.ets、ApiClient.ets 旧响应阻断。高额度 Neon 负责页面导航回收，主线负责接入、缓存和隔离复验。仅修正换号或会话确已失效时的残留，正常查看和返回不改变。

E01 补充范围为 common/Http.ets 的换号后迟到读请求、common/PageCache.ets 的延迟写、common/Store.ets 的账号边界。保留个人离线文件、收藏及其他系统设置，不碰播放器。

P 服务端登记　插件用途分类 server/plugins/{manager,purposes}.py、server/api/v1/m3_router.py、tests/test_plugin_purposes.py，网页 api/averaV1.ts 和 components/admin/{PluginsMcpBackupPanels,PluginFilters}.tsx。小说导出 server/compat/m35_compat.py、server/media/story_art.py、server/ai/subtitles.py、tests/test_illustrated_export.py 和网页 pages/StoryModePage.tsx 及客户端服务薄适配。衣橱分类保持原有交互，server/ai/vision.py、tests/test_wardrobe_target.py。先隔离开发，K 客户端收口后合入。国产片与网盘保护单独登记 Q。

### 05R4-K-客户端 · 2026-12-16 09:22:02 · 从评分找回一幕，换号后隔离旧记录

Windows 桌面、Android 和鸿蒙独立客户端包及离线验收材料留存。安卓、桌面核实样片播放，鸿蒙模拟器核到定位与换号，ARM 真机播放待验。最近任务实验出现瞬时露帧，未启用。

高额度 Neon 负责两端个人评分与鸿蒙换号页面候选，主线复核接口条件、星级、旧账号栈、缓存及读请求，再在独立样库复验。保留旧端既有评分用语，未擅改首页、任务预览或播放行为。

P 导出端登记　网页 api/client.ts 仅增加图文要求，保留已有其他会话本地差异。鸿蒙 common/ChaptersApi.ets、pages/StoryModePage.ets。Flutter lib/pages/detail_page.dart lib/core/api_client.dart lib/core/story_export.dart android/app/src/main/kotlin/io/github/dogmicats/avera/MainActivity.kt ios/Runner/AppDelegate.swift test/story_export_test.dart。系统保存使用独立通道，只允许用户明确点击后选择位置，播放通道、权限与内核保持原样。Neon 高额度单端顺次提出候选，主线复核整合。

P 衣橱补充　server/media/wardrobe_portrait.py 收口单人头像参照、同一张图逐脸核对、保守取景。复用本地已有模型，参照特征仅作限量短时内存缓存，禁止额外下载、上传或持久化向量。画像路由校验所属作品、人物和可见库。本批不改其他人像、衣着打分或视觉检索。

Q 网页第一步登记　apps/web/src/components/media/{PosterCard,CreatorWallView,LibraryCoverHint}.tsx，types/amane.ts 小字段增量。高额度 Neon 在独立副本处理无图状态，保留有图和本地新装首屏。后台由主线另作事实核实，同步移动端。

P 合用 server/media/scene_art.py 已有单片本地取景函数。仅公开内部名称供导出调用，保留其多片源拒绝猜测、云盘与 STRM 拦截、临时文件和容量上限。

### 05R4-P · 2026-12-16 10:59:32 · 把章节写回故事、离线图文、人物取景与插件用途

8780 已更新。两稿图文导出、写作输入和结尾核对、衣橱目标取景、插件自动分类已留存。真实试写限两章，授权已用尽。国产片与网盘展示另批独立推进。

前端、复核、续接分别处理。两端可在本机运行 `python -B .avera-local/partners/work.py status` 查询主题。实作按产品主题续接，由同一条会话接收变动片段和经核实的结论，指明接受或退回的差异。敏感材料、历史稿件和密钥不送审。评审独立只读。续接失败先核实身份/额度，必要时只带最小交接开新话题。插件主题同一会话第二次只交付三行差异。已验证续接，未将账单变化当作结论。

### 05R4-P-客户端 · 2026-12-16 11:31:01 · 按稿件保存离线图文

桌面、安卓和鸿蒙包与两稿导出独立证据已留存。安卓与鸿蒙实测为模拟器，iOS 仅源码。

国产片后续开发登记 `server/domains/{creators,creator_profiles,creator_enrichment,credit_repair,library_art,local_metadata,query_builder}.py`、`server/media/{cn_parser,western_parser,metadata_common}.py`、`server/providers/local_dir.py`、`server/compat/router.py` 和对应测试。域名旧关联先预览，再在副本核对回退，不自动打开云视频或写回媒体。

Q 追加用户反馈的动态肖像误拒。开发角色接手 `server/media/live_portrait.py`、`server/domains/actor_warmup.py`、`tests/test_portrait_selection.py`。先核实本地取样、目标本人和头像尺寸的实际清晰度。仅复查数值，保留存量、手选、网盘跳过和播放优先，队列不批量重排。

Neon 前端分工补记，管理面板 `apps/web/src/components/admin/WarmupPanel.tsx` 仅为未命中的条目补充单次继续找，复用现有任务和行内状态。网页无图卡、创作者墙与类型只做扩展，不取代有封面卡片。影像、队列和用户库资料均不交由 CLI。

Q 客户端另批登记。鸿蒙 `common/Types.ets`、`view/PosterCard.ets`、`pages/MediaWarmup.ets`，Flutter `core/models.dart`、`widgets/{poster_card,glass_kit,media_warmup}.dart`。无图卡只显示服务端片库事实，沿用已有创作者事实展示。未命中任务按单条继续找。交由 Neon 高额度订阅 CLI 候选，逐端复核，禁止改播放器。

无图卡实拍追补 `server/api/v1/creators_router.py`。创作者名下和未归属列表按同一权限范围显示索引信息，目录提示只给管理员，禁止从目录猜测作者。

### 05R4-Q · 2026-12-16 12:52:29 · 动态肖像取样、国产导入署名与无图浏览

网页版与服务已到 8780，国产旧误关联已按限定范围订正，历史头像不批量重做。本机包、镜像与回退点留存，移动客户端另批。

Neon 提交网页卡片、任务入口和模板候选，Codex 修正会话异常、署名精确判重、窄屏与续查。Neon 两次独立复核要求检查队满、隐藏库、切号及真人成品。主线已补证三标签和直链、既有 15 个成品全帧回放及满队列实测。对未重制三位真人就关闭入口的建议不采纳，维持已有功能，明确候选与成片的证据边界。原有自动任务按原策略运行。移动候选另验，未命中不应出现停止，队满不得显示成功。

- 12:58 Q 客户端补记，开发整合在 apps/harmony/entry/src/main/ets/common/Safe.ets 同步保留新卡片所用的可选字段，缺少或异常时沿用旧展示。

- 13:04 Q 客户端测试补记，开发整合在 apps/mobile/test/warmup_board_test.dart、apps/mobile/test/cover_hint_test.dart 补同名演员错回执、忙碌连点、旧服与错链的回归。Neon 独立静态复核 q-mobile-check 提到这组风险。

### 05R4-Q-客户端 · 2026-12-16 13:46:36 · 无图作品保留辨认线索，单人肖像可再找一批

桌面、安卓与鸿蒙接上未命中续找和无图卡片。Windows 实机与两端模拟器已走通独立服务。整包与离线验收页同步。手机真机和 iOS 未验，三位真人仅核对抽样，未替换头像。

Neon 高额度本机 CLI 分别为无图卡与肖像提交四份隔离候选，独立复核提出同名错回执、队满、连点及切号风险。Codex 整合补上字段保留、窄卡放大、回执编号、异常与复测。一份格式异常的候选未采用。移动本轮未做跨账号真机切换，账号权限边界沿用服务端和网页隔离实测。

### 05R5 · 在同一台新装服务看见、播放、收藏并从原处继续 · 2026-12-16 13:52:08

1. 开发整合 Codex，从 d59756b 接续。已保留的五份成品及 05R4 不构成全部验收。按 P01/P05/P10 和四条连续路径逐一复查，保留未证实项，完成一批留可恢复副本并继续。
2. 第一组先走当前成品。只读实际本地目录、独立空卷、隔绝外网，以同一次浏览器操作测首卡与真实解码、收藏、直接关闭、重新登录与原文件进度。分开标明操作系统缓存条件。再对照两账号可见提示、离开及旧请求晚到、无模型。保护当前设置、个人数据和播放内核。跳过用户豁免的弹幕。
3. 初始记录限 `docs/ai-context/acks/web-delivery.md`、`docs/ai-context/CURRENT_STATE.md` 与私有 `.avera-local/drama06/web15/` 内脱敏验收证据；本轮后台核对 `server/ingest/pipeline.py`、`server/api/v1/router.py`、`server/ai/vision.py`、`tests/test_first_run_local.py`，前端核对 `apps/web/src/api/firstRun.ts`。变更前按复现增补范围。
4. 主线持有验收锁，集成构建另按需获取。前端与独立复核仅沿当前用户已绑定的高额度 Neon CLI，按最新安排不用其他号。旧双端独立巡检不唤醒。UID、账号、真实内容、路径与原始记录留在本地。
5. 未提交的网页五文件、规划、展示和旧本机草稿与本批分开，保护 8780 原服务和双媒体根当前读写。无额外模型试写、不启用新默认、不公开发布。

05R5 · 2026-12-16 14:03:26　P01/P05 快速离页与双账号。独立体验巡检 fived-first-ux 提出互清和详情被挤压。已核原来按用户与窗口分离，清空不会清掉对方，但原实现确实允许同一页晚到覆盖当前播放，两个 48 张首屏的轮次按旧入库排序，一方需等对方。单列实测登录手填时切换头像导致输入丢失。前端受托 Neon 当前账号，分开候选 `apps/web/src/api/firstRun.ts`、`apps/web/src/components/overlays/GlobalOverlays.tsx`、`apps/mobile/lib/core/experience_focus.dart`、`apps/harmony/entry/src/main/ets/common/ExperienceFocus.ets`。后端增加可选顺序值和同步测试，公共 API 旧调用按原请求兼容。核对 `packages/api-schema/openapi-v1.json` 对应小节，禁止无关更新。

05R5 · 2026-12-16 14:09:09　新增后台封面取帧 `server/media/fingerprint.py`、`tests/test_first_run_local.py`。同机测试图原峰值 21 线程，新配置 5 线程，输出文件字节相同。仅限制本地封面与预览共用的取帧缩放和编码，保留解码、构图、画质、播放器内核、云挂载与所有原来源判断。独立新装已取证 542 GB，498 视频、489 作品，后续用最终成品复查。

05R5 · 2026-12-16 14:14:41　A02 同组补充 `tests/test_siglip_engine.py`，对应已登记 `server/ai/vision.py`。核实剧照分析批次选定后再进入另一部本地影片是否还会优先。只在已有分析计划的额度内调序，保留范围、手动控制、无模型、后台公平进度和停用。本机候选验证加 `apps/mobile/test/experience_focus_test.dart` 和 `tests/test_first_run_local.py`；集成主线统筹更新日志、版本检查及恢复说明。

05R5 · 2026-12-16 14:32:11　09.01/09.02，国产解析补漏。实测同一份本地样本在「管理片源」指定分类和「搬家向导」自动分类均有 498 份文件，489 与 481 部。相同版本两次独立扫描证明唯一差异组为 5 目录的 9 个不同文件共用一个推广域名，网址中的字母数字被解析成同一厂牌号码。8780 旧数据只读查该号无记录，未重扫或重写。登记 `server/media/metadata_common.py`、`server/media/cn_parser.py`、`server/media/classifier.py`、`server/db/canonical.py`、`tests/test_domestic_credits.py`，核对 `server/providers/local_dir.py`、`server/domains/creator_enrichment.py` 文件名入口；只修自动取号，不动旁挂、用户编辑、真实版本和已有资料，不接外部来源。保留原来支持的紧贴站点的真番号。

05R5 · 2026-12-16 14:44:01 登记 D02 / S03、T05，冷启动实测浏览器音轨推进 29.6 秒仍无视频宽度。读专项全文和旧 self 246cb61 PlayerView 首帧门槛。仅排除未显示视频的错误续播和误记看完，补用户主动恢复，保留原内核、播放默认值、网络边界和其他作者既有改动。Neon 按本机同主题最小片段提交 `apps/web/src/pages/PlayerPage.tsx` 候选，Codex 复核并做有无画面和有效续播实机对照。

05R5 续 · 2026-12-16 15:08:11 · 用户要求同步多端，02.01 / C02。安卓实测详情快捷加入仍直接写稍后，鸿蒙详情及每日划卡也有同路。先保留现有 Web 悉数选片、详情、喜欢、清单和历史稍后，只对齐本次临时选择和明确留到以后。实作先在本地隔离副本关联同主题，05R5 更新后再单独合入，不能混进 NAS 镜像。Neon 主责候选，Codex 复核权限及账号切换、手动转存、设备验收。双方同意只保存本次设备内的选择和明确转存；不做震动、额外标签、更改播放，也不把锁屏当退出，受已有隐私遮罩和身份变更保护。
- 限定 Flutter `apps/mobile/lib/core/{app_state,tonight}.dart`、`widgets/{tonight,poster_card}.dart`、`pages/{home_page,library_page,detail_page,profile_page,discover_page}.dart`，`apps/mobile/test/tonight_test.dart`。鸿蒙 `apps/harmony/entry/src/main/ets/common/{Tonight,Store}.ets`、`view/{Tonight,PosterCard}.ets`、`pages/{HomeTab,LibraryTab,LibraryPage,MediaSwipePage,DetailPage,ProfileTab,WatchLaterPage}.ets`。同一既有按账号筛选接口，缺资料或无文件继续可见。

### 05R5 · 2026-12-16 15:51:03 · 先看见，再选片，画面出来才记为看过

新装本地大目录、账号输入、首屏优先、浏览器无画面与恢复在独立数据实测。个人实例完成备份与更新，保留现场数据和旧版恢复路径。移动端今晚候选另批核实。

Neon 的只读复核建议补验旧数据、断点、慢首帧、拥堵和账号切换，未建议无条件全量发布。已对在用库只读排查假编号、演练旧版、复验页退与主动回看、慢加载、合批及两账号隔离。限此个人实例，未批改其他安装的历史编号，强杀进程与多设备同时离线写回不作无损承诺。没有为验证补配真实模型或改变解码参数。

05R5 客户端续 · 2026-12-16 15:54:46　鸿蒙与已实测的安卓首页对齐，在 `apps/harmony/entry/src/main/ets/view/HeroBanner.ets` 原播放、详情旁补同一临时选择，保留现有海报、布局与预览。详情原稍后入口经长按并确认；片库多选、已留到以后、左右滑动反向操作与已有账号均不得误写。模拟器只改专用空白环境的绘图驱动，播放器配置冻结。

05R5 客户端续 · 2026-12-16 15:56:02 补登记 `apps/harmony/entry/src/main/ets/view/BrowseGrid.ets`。同一位置已有整理多选长按，仅普通作用域分派至今晚候选，整理范围按原逻辑进入多选，保留其原手感。

05R5 客户端实测补项 · 2026-12-16 16:04:48　从「只有资料」进入详情，安卓仍常驻播放和下载；鸿蒙也有类似的默认入口。按 02.01 原反馈和已验网页资料流，增补 `apps/mobile/lib/widgets/source_finder.dart`、`apps/mobile/test/source_finder_test.dart`、`apps/harmony/entry/src/main/ets/view/SourceFinder.ets` 与原已登记的详情页、今晚候选。仅限现有账号权限内的片源查找、复制及库内单文件归属核对，不改变服务端权限或自动嗅探；明确指定前只预览，使用隔离演示库验证，绝不触碰个人归属。保护离线缓存和播放内核。

05R5 客户端续 · 2026-12-16 16:07:42　`apps/mobile/lib/core/models.dart` 的详情补存内容类型与是否确实收到文件列表；鸿蒙 `apps/harmony/entry/src/main/ets/common/{Types,Safe}.ets` 保留检索用编号与文件数量，不改变片长换算或空值兼容。新页禁止猜测私密片名作站外关键词。详情手动关联后返回候选刷新状态，当前测试数据为独立本地临时库。

05R5 客户端复验 · 2026-12-16 16:24:48　补登记 `apps/harmony/tests/tonight.test.cjs`，与现有 ArkTS 适配器测试同一路径。覆盖 24 部上限、重复项与顺序、重加后迟到移除、滑卡撤销与换号、文件状态与重复换算，避免把模拟器点击当成全部边界证据。

05R5 客户端复验续 · 2026-12-16 16:26:06　原生回归发现 `apps/harmony/tests/edition_progress.test.cjs` 加载器只认 Types，与已存在的 Parts 真实依赖不符；`apps/harmony/tests/experience_focus.test.cjs` 沿用后台静默、回前台原样重发的旧断言，与本轮已改的退后台显式退让与序号不符。同期修复测试，不修改内核。保留原账号和并发约束，新增对空批次、序号、重复退后台和迟到释放的核对。

05R5 客户端 · 2026-12-16 16:57:58　按最新用户约定沿场景合并改动和受影响范围验证，已有证据可用时复用。对照 02.01 发现 Flutter 「每日推荐 → 快选」误接普通片库，登记在原首页范围外补 `apps/mobile/lib/widgets/daily_quick_pick.dart`、`apps/mobile/test/daily_quick_pick_test.dart`。高额度 Neon 续用原主题读鸿蒙滑卡源码，在单份隔离副本提交候选；主线复核，保护历史稍后、桥段、账户与现有播放。

### 05R5-客户端 · 2026-12-16 17:29:48 · 手机两端从每日挑选到核对文件，保留稍后与原片

手机每日快选、今晚候选、片源状态与管理员指定及撤销已留存。安卓模拟器完成实播、前后台、切访客与回收，鸿蒙模拟器完成滑卡、撤回、资料及归属往返。两端清单与独立合包已核对。系统最近任务仍可能显示当前页面，未做隐私放行。ARM 鸿蒙播放与 iOS 未验。不重切 NAS。

高额度 Neon 与 Codex 按原历次授权分工。前端候选含每日逐片选择，上下浏览经新现场差异补齐，主线简化交互、核对隔离和收回范围。首轮复核认为整包路径缺证，补充安卓本包与鸿蒙完整计数后，独立巡检认为本机挑片可单独交付，最近任务风险保留。下一次有相关设备或候选变更时用非敏感对照核对切窗、切到桌面再看和切号瞬间，不得把软件内清空说成系统遮蔽。按用户本轮决定，相邻场景集中修验，低风险改动复用依赖和条件未变的证据。人身隐私、身份、媒体、迁移、内核和实际切换继续严格核验。

### 05R6 · 2026-12-16 17:47:28 · 05R5 后续，入口与复核同一批

当前为主线开发整合，基于 `d1bfe71`。E01/E02，系统最近任务显示当前片名，旧实验仍露过渡帧。按用户要求处理遗留风险，安卓只做可由用户选择的本机缩略图保护，默认和原有使用不变。高额度 Neon 负责隔离前端，Codex 核实系统 API、实包和对照。登记 `apps/mobile/lib/pages/tools_settings_pages.dart`、`apps/mobile/lib/widgets/recent_preview.dart`、`apps/mobile/android/app/src/main/kotlin/io/github/dogmicats/avera/MainActivity.kt`、`apps/mobile/test/recent_preview_test.dart`。仅新增独立本机通道，不改公共播放桥、画中画、投屏、锁屏、系统截图与权限。B01–B06 / P03–P05、P10 先核对一周后未读、同作品多事件、来源异常、跨入口等待与资料去向。独立环境验证，已有其他会话的标签、播放与规划修改全程隔离。

### 05R6-B · 2026-12-16 17:55:48 · 国产创作者与资料来源

用户从 NAS 实际看到创作者只有首字，69 条宣传文件名被拿来作片名、例举和乱序显示，网盘封面没有起作用。另要求仅资料标明来处。主线开发整合接单，优先复核 8780 当前入口和只读统计。同一批实作范围为 `server/domains/{library_art,creators,creator_profiles,query_builder,catalog_origin}.py`、`server/media/cn_parser.py`、`server/compat/router.py`、`server/api/v1/{router,creators_router}.py`、`server/providers/{base,local_dir}.py`、对应 tests 及 `apps/web/src/components/media/{CreatorWallView,CreatorWorkShelf,LibraryCoverHint,PosterCard}.tsx`。`apps/web/src/pages/DetailPage.tsx` 和 `apps/web/src/types/amane.ts` 内只作本项增量，原有其他会话未提交修改保持不变。按真实证据决定落点，再登记多端。高额度 Neon 独立评审建议将无图作品做紧凑索引，保留每个文件和操作；主线负责资料依据、兼容、身份隔离、旧库验证与实际整合。不擅自洗库、合片、读取网盘正片、从观看行为自动取图或改播放默认。

### 05R6-B · 2026-12-16 17:58:31 · 用户补充去掉默认分组及可确认删除资料

用户指定移除内置“未看 4K、最近入库”，保留真实自建分组和筛选。新增 `apps/web/src/pages/LibraryPage.tsx`。仅资料条目在影片详情更多菜单中提供二次确认删除，全库没有任何片源才可删除，鉴权、并发和可恢复路径独立核实。仅实作功能，未授权在 NAS 试删真实条目。补充 `apps/web/src/components/media/MetadataRemoval.tsx`、`apps/web/src/api/catalogMetadata.ts`、`server/domains/catalog_removal.py`、`server/db/{connection,schema}.py`（如有必要）、`tests/test_catalog_{origin,removal}.py` 与头部和卡片关联的既有测试。

### 05R6-B · 2026-12-16 18:07:55 · 真实旧编号冲突和图片证据

只读查出无片源条目中有 4293 条本地编号与另一条旧编号相同。删除后旧链接不能落到别片；`server/compat/m35_compat.py` 与原兼容详情共用删后 ID 保护。只留已删除数字 ID 和短时可撤销的原行，保留个人数据，删除仅资料，不进文件清理。`server/media/creator_titles.py` 与 `tests/test_library_art.py` 负责国产展示投影。CloudDrive2 用户仅授权目录缓存结构与命中计数，查询已结束，未读账号凭据和媒体。

### 05R6-B · 2026-12-16 18:14:38 · 同一作品在各端找得到

多端补充范围 `apps/mobile/lib/core/models.dart`、`apps/mobile/lib/pages/{creators_page,detail_page}.dart`、`apps/mobile/lib/widgets/{poster_card,metadata_removal}.dart`、`apps/mobile/test/catalog_cards_test.dart` 及 `apps/harmony/entry/src/main/ets/{pages/CreatorsPage,pages/DetailPage,common/Types,common/Safe,view/PosterCard,view/MetadataRemoval}.ets`，Web `apps/web/src/api/averaV1.ts`。仅针对创作者作品翻页、无图与来源显示，更多里的元数据删除与撤销按同一身份及全库保护。暂不操作真实手机，不动播放内核。

### 05R6-B · 2026-12-16 18:17:08 · 撤销与登录态

`apps/web/src/state/appStore.tsx` 与 `apps/web/src/components/overlays/GlobalOverlays.tsx` 只增加可选的就地撤销操作。离开影片后回到原列表，无需再过中间页。仅原账号会话短时可用，不持久化撤销凭据，不改变其他提示。

### 05R6-B · 2026-12-16 18:21:40 · 插件卸载

用户要求能删除插件。主线负责 `server/plugins/manager.py`、`server/api/v1/m3_router.py`、`server/caretaker/service.py`（如涉及计划任务）、`tests/test_plugin_removal.py`。高额度 Neon 在隔离副本实作 `apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`，主线对接 `apps/web/src/api/averaV1.ts`。移出已安装列表及生效的入口，不破坏挂载的插件源文件、用户配置或媒体。必须重载、重启后仍不自动回来，恢复后默认停用。仅在独立数据试卸载。用户要求验后立即清理本轮临时文件，保留可运行产物、回退节点和必要证据。

### 05R6-C · 2026-12-16 18:27:25 · 追更来源时效及 R18 离线承接

用户在追更来源看到 JavDB、JavBus 都超时，追问 R18dev 旧项目的离线做法。主线开发整合登记 `server/ai/search_and_curate.py`、`server/compat/m35_compat.py`、`server/scraper/{adapters,engine,mirrors,r18_offline}.py`、`server/domains/radar_shelf.py`、`server/api/v1/{m2_router,m3_router}.py`、`server/context.py` 及针对性 tests，必要的网盘 / 旧库访问按用户确认范围。Neon 主责 `apps/web/src/pages/RadarPage.tsx`，主线对接 `apps/web/src/types/amane.ts`。健康记录仅反映最后一次实际检查，不凭入站首页检测恢复，不绕过站点的年龄和登录校验。旧 self 对照 `246cb61` 中的 `nas/r18_update.py`、`nas/watch_scan.py`、`extensions/public/radar/server_ext.py`，未混用上游私有代码。

### 05R6-C · 2026-12-16 18:32:28 · R18 面向新装用户

用户澄清不能依赖其旧服务。停止旧目录方案，未访问旧 Amane 数据。所有用户通过 AVera 主动获取公开 R18.dev 包或导入同格式文件，选择更新方式。补充 `server/scraper/r18_index.py`、`server/app.py`、`tests/test_r18_offline.py`、`apps/web/src/components/admin/{ScraperCenterPanel,R18OfflinePanel}.tsx`。解析仅取公开字段，不执行源 SQL，不随应用分发数据，隔离验证含实际公共包，验完立即清理。

### 05R6-C · 2026-12-16 18:36:59 · 热门短剧缺图

主线接手 `server/ingest/{drama_art,drama_catalog,drama_tracker,drama_library}.py`、`server/plugins/{site_defaults.json,site_adapters.py}`、相关 tests 与 `apps/web/src/components/media/{DramaCatalog,DramaPoster}.tsx`。按来源实测首屏与后续页，修复请求、缓存、降级中的真故障，保留跟踪依据、当前订阅和外链访问限制。不保存临时外链或图片到项目。

### 05R6-B · 2026-12-16 18:38:44 · 搜索开关

用户指定魔法棒代替两颗模式胶囊，关键词结果少时可点开 AI。`apps/web/src/components/overlays/GlobalOverlays.tsx`、`apps/mobile/lib/pages/discover_page.dart`、`apps/harmony/entry/src/main/ets/pages/SearchPage.ets` 由 Neon 隔离候选后集成。默认仍是关键词，已有本地描述搜索保留，不自动调用付费模型，明示进入后仅主动搜索可调用，取消与降级不丢结果。初始验收“少”按 0–3 部。

05R6-C · 2026-12-16 18:41:43 · `server/ai/radar_sources.py` 共用追更来源的真实连接诊断；区分请求失败、验证页与未匹配作品。既有追更、单独重查和冷却不越权。

### 05R6-D · 2026-12-16 18:47:31 · 单章换视角与私有封面补齐

用户明确保留视觉小说现有框架。主线仅核对 `server/ai/chapter_voice.py` 的单章改写校验、`tests/test_chapter_voice.py`，复现第一、第三人称互换误判，保留故事一致性、原稿和单次请求。创作者墙 / 详情沿用已有单用户封面与已授权作品，`server/api/v1/creators_router.py`、`server/domains/{creators,query_builder}.py`、`apps/web/src/pages/{DetailPage,PlayerPage}.tsx` 及对应 tests，按需复用当前用户已解码画面，不增加挂载读取，不改播放内核，不触碰并行的标签工作。

05R6-D · 2026-12-16 18:48:38 · 用户要求同片同模型恢复段落文笔、成年亲密场面和不同视角的质感。补充 `server/ai/novel.py`、`server/ai/novel_source.py`、`server/ai/subtitles.py` 正文提示组装及相关小说 tests；不改变章节、稿本、模型选择或总请求预算，保留四条跨章要求。高额度 Neon 独立审读脱敏的新旧系统要求。真实模型限额外明确授权。

### 05R6-D · 2026-12-16 19:02:43 · 夜间订阅任务告警、各端补齐与本地证据

确认私有 RSS 插件夜间计划在白天误报超时。主线接手 `server/caretaker/service.py`、`server/app.py` 与任务测试，严格区分插件执行失败、外部脚本心跳和停机错过窗口。恢复只适用于可证实的误报，不触发外部执行，不改用户日程。高额度 Neon 继续 `apps/harmony/entry/src/main/ets/pages/CreatorsPage.ets`。正式构包及短剧封面在同一体验交付节点合并。小说四次同模型对照已完成，原稿与上一稿未变，原始请求未交给 Neon。独立评审同意精简堆叠指令、恢复具体感受，保留既定意愿与叙事事实；不接受再按字面相似度另设一档拒稿。

05R6-C · 2026-12-16 19:09:36 · 短剧封面补图 UI 的实际文件为 `apps/web/src/components/media/{DramaCatalog,DramaLibrary}.tsx`，由 Neon 候选、主线整合。现有管理权限和修复入口支持首批单源封面重取。

05R6-B/C · 2026-12-16 19:12:58 · `server/api/v1/short_dramas.py` 明确区分补封面请求与重试分页。`server/api/v1/m35_router.py`、`server/domains/media_experience.py` 及已登记的 compat，控制自选静态图作用域和鉴权。只共享当前用户有权看到的作品图，不替代创作者本人肖像。

05R6-B · 2026-12-16 19:16:42 · Neon 隔离实作 `apps/web/src/components/media/FrameAsCover.tsx`，主线在播放页现有“存片段 / 动图”面板接线，保留原控件。仅明确点击，读取浏览器当前显示的有效一帧，保存到本人已获授权影片的自选封面，不触碰原片与共享锁，不使用用户浏览数据造图。

05R6-B · 2026-12-16 19:21:20 · 对齐来源与已授权仅资料撤回。Neon 独立在 Flutter `apps/mobile/lib/core/{models,api_client}.dart`、`apps/mobile/lib/{pages/detail_page,widgets/poster_card}.dart`、鸿蒙 `apps/harmony/entry/src/main/ets/common/{Safe,Types}.ets`、`pages/DetailPage.ets`、`view/PosterCard.ets` 产出候选。只显示服务端允许的来源和操作，二次确认、可撤销、禁止删除真实媒体，未通过隔离前不交付。

### 05R6-E · 2026-12-16 19:25:39 · 独立前端审核师共同交付

用户明确要求两边改动均保留并合入同一版。请审核师按原计划完善前端，保留未提交工作；主线用只读快照比对、独立目录构包，合并时按差异集处理冲突，避免整文件覆盖与重置。交叉点 `apps/web/src/components/overlays/GlobalOverlays.tsx`（魔法棒与搜索、撤销通知 / 隐私遮罩与弹层）、`components/media/PosterCard.tsx`（来源和干净编号 / 标题布局）、`pages/LibraryPage.tsx`（移除内建分组 / 筛选收起），及本轮 Web 页面、样式与功能接线。保留已投用的本地注记版本行为。编译错误、身份边界、缩窄和真实交互集中复核。后端 / 桌面最终以并入审核修改的同一 Web 产物为准。

### 05R6-F · 2026-12-16 19:48:52 · 插件协作与并行验收

用户要求直接与插件开发会话同步。已确认由该会话独立维护外部插件、候选组件、模拟队列和交接清单。主线维护 `server/mcp/{server,router}.py`、`server/api/v1/m3_router.py`、`server/plugins/manager.py`、`apps/web/src/pages/RadarPage.tsx` 和 `apps/web/src/components/plugins/` 的通用受信任入口，以及 `tests/test_mcp_plugin_identity.py`。核对真实身份、当前账号、版本、停用后隐藏、关闭后回原位置。私人适配只在本地独立构包中集成，公版不携带私有脚本、来源或名称。无授权不启动外部调度、不动队列、不支付或投递。另补 `server/domains/discovery.py` 相似影片卡片的国产名称与图像，沿用原有推荐权重。

### 05R6-G · 2026-12-16 19:54:47 · 重审全量接口与 MCP 扩充

用户要求脱离最初 28 个工具，逐项审视当前 AVera 服务能力，补足适合经 MCP 开放的使用场景，区分主站授权与永久不转交边界。主线维护 `server/mcp/`、`server/api/v1/` 必要对接、配套 `tools/` 覆盖清单与 `tests/` 精确契约，Web 管理页复用现有工具入口。无通用 HTTP/SQL 转发、无主机命令或 NAS 调度权限、无凭据及跨用户信息外发；高影响动作的授权边界不被开发权限替代。高额度 Neon 仅接收脱敏的页面文件或问题，交叉评审与宿主面板候选，插件开发会话保留私有实现。

### 05R7 · 2026-12-16 20:15:01 · 下载中心分工与保护

用户在已授权同步的插件会话确认由主程序开发统一下载中心，按账号持久队列和资源防重、优先级、暂停与取消、登录和目录映射、回查、入库确认、异常、权限与原下载桥兼容。主线登记 `server/{downloads,plugins,ingest,mcp,caretaker,api/v1,db}/`、`server/context.py`、`server/app.py`、相关 `tests/` 以及 `apps/web/src/components/downloads/`、`apps/web/src/api/downloads.ts`、订阅池、路由和受信任扩展接线。私有服务和旧订阅插件由对方在仓外独立适配，实名凭据不经对话。当前只读快照分开，新增下载调度不准自动接管或重复投递。默认不启用实际派送，合成回执与两账号实测后才合入。

### 05R7-A · 2026-12-16 20:41:49 · 独立接收服务和受控登录

确认旧只读版本、原队列和既有确认均保留。05R6 于 20:30:10 核对上线，演练目录已清。05R7 另含 `server/config.py` 的默认关闭派送开关及 `apps/web/src/App.tsx` 和管理页链接。新选择按原用户要求绑定接收服务，缺资源仅原来源可补一次，旧任务不改投。高额度 Neon 分工只改下载中心两个组件和管理页能力展示，主线负责接口、接线和独立验收。现有五处本机标注照旧保护。

### 05R7-B · 2026-12-16 20:43:34 · 用户个性化分流

通用客户端及服务端默认每次选择，不预装平台关系。可由本人为不同链接类型设置首选服务，私有插件自行给出用户配置，原选择只绑定一次。默认偏好只影响此后明确选择的任务。另核对本轮前端候选不展示特定平台的预设示例。

### 05R7-C · 2026-12-16 20:50:56 · 真实入口与相邻路径

`apps/web/src/components/PoolHandoff.tsx` 接入下载中心选择、服务等待和跨账号刷新，`components/admin/PluginsMcpBackupPanels.tsx` 加导航。主程序只接受当前人已有具体链接，服务偏好由本人指定，现有下载桥保持可用。旧队列回执与新队列相互防重，未接管。

### 05R7-D · 2026-12-16 20:53:02 · 手机从订阅池跟进服务器队列

高额度 Neon 在隔离副本负责 `apps/mobile/lib/widgets/download_center.dart` 与 `apps/harmony/entry/src/main/ets/view/DownloadCenter.ets`。主线在 `apps/mobile/lib/pages/discover_page.dart`、`apps/harmony/entry/src/main/ets/{pages/SubscriptionPoolPage,common/ApiClient}.ets` 接线，处理手动选链、每人独立、明确接收服务与旧服兼容，配套原生验证。服务器下载与已有本机离线缓存分开，不调整播放器。另核验原生最近任务开关。

### 05R7-E · 2026-12-16 20:55:13 · MCP 身份与受控能力

在 05R6-G 已登记范围补入 `server/auth.py`，专用 MCP 令牌收口已用的片库列表兼容、允许库定向通知和 MCP，通过原登录态执行的敏感动作不委托。`server/mcp/`、`server/plugins/manager.py`、`server/api/v1/router.py` 核对脚本、SDK、身份、调用和返回字段；保留单独 API、油猴、会话与现有媒体授权，增加越界回归。维护精确工具集合和全 HTTP 覆盖清单。

### 05R7-F · 2026-12-16 21:03:05 · 分库和隐藏分组

登记 `server/ai/search_and_curate.py` 的偏好聚合。片目过滤已做在每日推荐，但权重汇总未做，导致受限账号能读到未授权演员、标签。复用原有分库与隐藏规则；不改评分公式、不额外生成资源。`server/mcp/__main__.py` 对齐 HTTP 的账号、工具与权限，CLI 只接受宿主已签发的凭证，不凭环境里的权限字符串操作默认账号。

### 05R7-G · 2026-12-16 21:18:51 · 最终体验与回看

Neon 独立建议补标签、相似片、组合筛选、改动记录、撤销与可信插件风险提示。主线采纳。`server/mcp/`、`server/db/schema.py`、`server/domains/{personal_updates,discovery}.py`、`apps/web/src/components/admin/{ExternalAccess,AccessGuide,AssistantHistory}.tsx` 和回归。保留我的标签在本人入口，工具不混用。MCP 仅对新增收藏、稍后看和评分提供近期改动回退，不撤回已发送的外部动作。不引入任意转发。插件是同进程受信代码，角色权限与进程隔离分开告知。

### 05R7-H · 2026-12-16 21:34:04 · 外部授权与主线复核（开发 / 主线整合）
- 范围沿用 A–G。插件会话负责独立适配，公版只提供外部服务先授权再由本人刷新状态的通用路径，无外链与具体分流。回归包含未绑定、重名接管、缺目录、重复交付和撤销。旧任务和真实服务保持原样。并行核对两端下载入口，打包仅在隔离目录执行。

### 05R7-I · 2026-12-16 21:54:55 · 交付前风险复核
- 复核范围为 MCP 设置并发、预览所属连接、个人改动记录、下载中心与两端入口。允许扩展 `server/api/v1/m3_router.py`、`apps/web/src/api/averaV1.ts`、已有开发与测试面。新稿的 UI 旧值不得重新开权，旧授权被撤销后不可复用旧预览。插件写入保留既有开关，不通过 MCP 改动开关。
- 高额度 Neon 独立建议核对待核实收口、双管理端冲突、卸载服务与撤销冲突。已采用冲突保护、同名服务防替换和人话说明。未采纳强制改选新服务（原服务可等待，不能自动改投）。信任开关保持两步，确认需要主动表明理解运行风险。

### 05R7-J · 2026-12-16 21:57:28 · 首页创作者标题与入口复验
- Android 14 隔离模拟器首页推荐的语义树出现“内部编号 + 推广串”，已采样。临时数据不含真实视频。纳入旧版已有的国产命名修订，在 `server/compat/`、`server/domains/` 及两端对应首页和卡片的原数据解析路径追查；若后端能统一提供，保持客户端版式和交互。回归用户锁定标题、原文件与原始字段。

### 05R7-K · 2026-12-16 22:09:43 · 安卓现场复现补正
- E02 / S46。独立 Android 14 三键模拟器在开启系统开关后，退回桌面再看为白色占位，直接进入任务切换器停留 6 秒仍露出内容。独立包实验仅在该本机选项开启、普通全屏窗口失焦时遮住应用，恢复焦点即撤，分屏与画中画排除。未改系统权限、截图能力、解码参数或旧后台播放逻辑。14 秒连续录屏核对稳定状态，切换瞬间、其他系统与真实设备不作保证。纳入上面登记的同一 Kotlin 文件、`recent_preview.dart` 和 `download_center.dart`。三键导航底部无遮挡并实点确认入队，旧暂停不变。

### 05R7-L · 2026-12-16 22:14:03 · 真入口复报
- 复验 `linked` 的双管理员异步退出时，第二个账号退出后立即导航，登录态曾恢复为第二个账号（POST 结束前页面重载）。纳入 `apps/web/src/state/appStore.tsx`、`apps/web/src/adapters/transport.ts` 及隔离多页验证。目标为明确退出后不靠旧 Cookie 回来，保留显式重新登录和桌面钥匙串。协议、密码、鉴权强度与公版基础设置不变。
- 安卓首页服务 18 个创作者卡片已按权限清洗，屏幕仍将空番号补回内部编号。补充登记 `apps/mobile/lib/pages/home_page.dart`，高额度 Neon 在独立副本核对标签和缺图视觉。保留排布、手势与跳转。

### 05R7-M · 2026-12-16 22:33:05 · 手机从首页进入详情
- 隔离模拟器相似推荐出现内部编号，详情另有空番号标签。扩展 `server/api/v1/m35_router.py`、`server/compat/m35_compat.py`，并在已登记的 `server/domains/discovery.py`、`server/mcp/views.py`、`tests/test_library_art.py` 统一相似及同系列的当前账号展示，保留排序。高额度 Neon 延用原上下文，仅处理 `apps/mobile/lib/pages/detail_page.dart` 局部。无图横幅、竖图和标题区分别说明创作者、片源和片名。复查 MCP 审查表，把手动生成和删除演员动图归回界面，图片读取仍不提供。

### 05R8-A · 2026-12-16 23:14:04 · 网盘保存到 NAS 的管理页
- 旧 self 246cb61 的 IngestManagerPage、IngestCard、IngestSummary 及服务端处理函数对照本地保存专项。现有管理卡藏在 AI 设置里，详情入口只能查当前作品，列表疑似与实际队列方向相反。用户要求按旧鸿蒙版管理进度和启停，须分清本机离线、接收服务和网盘到 NAS。补齐专页、总览和按项操作，从我的和详情都能直达，不替用户自动搬运。
- 主线负责 `server/ingest/local_copies.py`、`server/api/v1/local_copies.py`、`tests/test_local_copies.py` 等受影响位置，登记 `apps/harmony/entry/src/main/ets/pages/{LocalCopies,LocalCopiesPage,ProfileTab,DetailPage}.ets`、`apps/harmony/entry/src/main/resources/base/profile/main_pages.json`、`apps/mobile/lib/{widgets/local_copies,pages/mine_page,pages/detail_page}.dart`、`apps/web/src/components/{admin/LocalCopyManager,LocalCopies}.tsx`、网页个人页、设置及任务入口、三端对应测试。高额度 Neon 隔离实作，主线复核。保留原管理入口、版本选择、主动授权、回退和媒体写入边界。
- 对方会话负责私有磁力补选与飞牛挂载。主线负责仅两个只读目录隔离核查、原有挂载保留及本地样片对账，候选未交接前不安装。

### 05R8-B · 2026-12-16 23:19:16 · 独立选择插件和启动准备
- 现有 `apps/web/src/components/plugins/SubscriptionReviewEntries.tsx` 的模式只接受只读或完整工作流。增加静态登记、只允许独立选择的受控入口，由已签名启用且版本和本人都相符的插件返回禁发状态，影子队列继续只读。个人名单、地址和组件不入仓；独立库演练身份、重复执行和恢复，另一个会话维护外部适配。
- 新增服务器验证范围 `tests/test_copy_queue.py`、`tests/test_copy_dashboard.py`，补实际运行顺序、速度样本、搜索、分批状态和账号隔离。

### 05R8-C · 2026-12-16 23:23:08 · 现有跨端入口核对
- 采用现有入口原件继续开发。Flutter 我的实际为 `apps/mobile/lib/pages/profile_page.dart`，原有管理页在 `apps/mobile/lib/widgets/local_copies.dart`。网页沿用管理中的「本地保存」，补登记 `apps/web/src/api/localCopies.ts` 和 `apps/web/src/components/downloads/DownloadsPage.tsx` 的直达入口，无需改动其他会话已改过的我的和详情页。保留旧版已确认控制和现有轮询约束。

### 05R8-D · 2026-12-16 23:34:53 · 任务与影片返回路径
- 主线合并高额度 Neon 的两端候选。联查 `server/api/v1/router.py` 的详情按影片键查找，Flutter 试用数字 ID 会误开或失效。当前页和进行中按已有来源配对查询，再将对应的键给客户端。补登记 `apps/mobile/test/local_copies_test.dart` 验证窄屏暂停、跨账号和缺少键时保护。保留旧服务端无队列时的列表，不允许没有证据的百分百或恢复承诺。

### 05R8-E · 2026-12-16 23:44:03 · 全端同一批任务
- 用户强调多端都要有。除「我的」直接进入外，补齐 `apps/harmony/entry/src/main/ets/pages/SubscriptionPoolPage.ets`、`apps/mobile/lib/widgets/download_center.dart` 的下载中心互通，新增 `apps/mobile/test/download_center_test.dart` 检查。先前已登记的本地保存管理页只在本人可见时更新，跨端开始或继续由空闲前台跟进。模拟器上已证实旧版筛选计数不刷新、整张卡高于屏幕时停轮询。修正可见生命周期和直接读取当前状态后，进入 38% 任务续到 41%、49%，点暂停变成 52%，后端实存 3,768,320 字节。
- 并行私人插件团队反馈独立取回方案，仅约定传输契约。另开隔离候选，当前挂载与 8780 交付保持禁发，未授权不将新传输投入使用。

### 05R8-F · 2026-12-16 23:55:44 · 视觉小说上游 400
- 真实使用报告追加排障。查到相同影片三次均为规划阶段 HTTP 400，未进入正文。`server/ai/llm_core.py` 丢弃上游原因，且任意 400 只要携带关闭思考选项都会重发，不能区分参数与内容、余额或服务限制。在不改既有写作流程、提示词、模型配置和原稿的前提下，用 `server/ai/llm_core.py`、`server/ai/subtitles.py` 和 `tests/test_llm_response_diagnostics.py` 收口安全分类和旧报错。仅本次获准单次大纲核验，不能延伸为再次试写。

### 05R8-G · 2026-12-17 00:04:10 · 可选单库传输候选及复核
- 本机隔离候选以本次冻结源码为底，另行验证 `server/plugins/manager.py`、`server/ingest/{local_copies,copy_queue,copy_files,mounted_exports}.py`、`server/api/v1/{local_copies,router}.py`、`tests/test_mounted_exports.py`。只有本人管理员为指定只读网盘来源显式配对才有效。必须保持原任务号，不静默读取慢挂载，不开放脚本命令或链接给助手。个人适配、运行环境与授权均在仓外，本次 8780 不启用新传输。
- Neon 独立回执提示并发与断点、前后台、重试与双版本来源风险。部分字节暂停、覆盖安装、两次续传、网页续传、查看核对状态、回到文件页及原片和副本摘要已分别取证。安卓实机规格的隔离虚拟机发现状态回执遮了真实状态和 0 字节空位，按现有列表真实状态显示，旧录屏不作为改后证明。大纲请求实测一回 HTTP 200，章节齐全，稿件记录和时间未变，之前拒绝原因不推定。

### 05R8-H · 2026-12-17 00:23:43 · 来源取回与旧稿保护
- 用户新增明确授权在 8780 部署挂载来源取回能力，限一个不足 1 GB 的公开样本，从保存到本地库走到媒体登记，旧执行端与队列保持。开发接单延展到 server/plugins/manager.py、server/api/v1/{router,local_copies}.py、server/ingest/{copy_queue,local_copies,mounted_exports}.py 与对应测试。已先在独立候选按服务缺失、本人权限、确认后暂停、回执未知、核对失败及不回落网盘验证。只注册通用能力，不入仓私有实现。
- 已发现并行鸿蒙改动，冻结此前已测试的本地保存客户端树，两处重叠只取先前确认的本批差异，不覆盖后来的工作区。Neon 三端实作经整合复核，与独立复核意见一致，重点复核旧会话回包、停止刷新、空库与主任务切换。
- 小说大纲实际一次获准的同模型复现完整，普通路径之后仍有 400；原始拒绝原因未保存，继续仅用脱敏报错和合成检验，不重试、不替换稿件。

### 05R8-I · 2026-12-17 00:30:21 · 片库入口
网页主线整合登记 apps/web/src/pages/LibraryPage.tsx。用户复报「有文件/仅资料」消失，a5c06c4 默认收起整个筛选区，原常用片源切换不可见。高额 Neon eight-stock-back 已在隔离副本提交单文件候选。保留其它条件默认收起和人物墙行为，常显原切换。回归目录互斥、旧链接、分组和窄屏。

### 05R8-J · 2026-12-17 00:34:41 · 合并前复核
- eight-errors-review 高额 Neon 提醒丢回执卡住、错误缓存和折叠条件冲突。按风险采纳显式提示、原请求号重核、保存设置与恢复时清除开关记忆、目录与仅资料互斥及旧链接校验。未采纳未确认取回状态就清理或重提，保留核对入口。web 原切换在桌面到 320 宽、目录冲突链接与三个人物/厂牌墙实测。
- 客户端与云端来源复核使用隔离用户和无声样本。鸿蒙模拟器和网页跨端同任务停续后双来源对账，真实手机覆盖安装保留原安装时点；安卓实机模拟器查看、停续、详情与后台停刷。iOS 尚无设备证据。此处不代表生产已换版，NAS 仍需回退与独立验收。

### 05R8-K · 2026-12-17 00:37:30 · 后端定版前冻结鸿蒙
用户现已明确暂停鸿蒙端开发，后端未定终版之前不再安排鸿蒙修改、构包、安装或接手并行页面。仅保留已覆盖安装的原成品和原始证据，后续服务器保持旧客户端兼容。其他端继续。

### 05R8-L · 2026-12-17 00:44:27 · 模型兼容性小范围复核
用户同意专门增加一位排障协作者。复核指出没有 param 的服务商文字可同时出现温度与推理，不能误判成开关不支持。继续限定 server/ai/llm_core.py 与 tests/test_llm_response_diagnostics.py，只对明确字段错误兼容。仍无模型调用。沿用同批前端与数据回退点，仅补受影响的服务端。

### 05R8 验收 · 2026-12-17 00:54:55
- 8780 备份、旧版恢复与隔离验证后切换。接收目录权限不变，额外两项业务云盘只读，样片目录单独隔离。全库有片源 12974、仅资料 4662、全部 17636。订阅池和原选择、队列摘要原样。主页资源、账号鉴权与补选规模使用真实服务核对。主站和子路径曾收到 1033，按既有授权仅恢复共享隧道，内网及公网均再次验到本批网页。
- 当前模型路径、接口、温度、禁用推理及凭据是否存在和独立读库预期相符，旧版没有保存四次失败的返回细分。临时协作只跑隔离真实 HTTP，模型调用没有增加。记录独立复核的后续测试隔离、等待期间暂停等风险。

### 05R9-A · 2026-12-17 01:04:03 · LTX 文件识别
开发主线整合接单。用户明确同意把三种 restored 后缀按 LTX 识别。修正 server/db/canonical.py、server/providers/local_dir.py、server/providers/base.py 与必要查询、筛选、旧库修复的最小适配及测试；网页 apps/web/src/pages/LibraryPage.tsx、移动 apps/mobile/lib/ 对应已有筛选与版本入口另行登记具体文件。沿用本人和来源权限，不改文件与已确认归属，不把普通破解一概视作 LTX。鸿蒙冻结，当前线上不启用新订阅派发。

### 05R9-B · 2026-12-17 01:06:47 · 多端与独立候选登记
- LTX 影片与演员筛选、标记颜色、常用条件，候选修改网页 apps/web/src/pages/{LibraryPage,ActorDetailPage,AdvancedFilterPage,MinePage}.tsx、components/media/MarkBadges.tsx，Flutter apps/mobile/lib/core/{browse_options,formatters}.dart。MinePage 的原批并行差异继续单独保留。服务端同源标签及旧资料补齐登记 server/domains/{query_builder,smart_groups}.py、server/scraper/{organizer,quality}.py、server/db/{canonical,connection,schema}.py、server/ingest/{inventory,sniffer}.py 以及 tests/test_ltx*.py，实际按影响范围调整，不重写个人选择。
- 另一个已授权会话的版本升级请求只在隔离副本核对，预留 server/downloads/*、server/plugins/manager.py、server/api/v1/downloads.py、server/db/schema.py、tests/test_download_upgrade.py。与本次 NAS 不共用工作树，不开投递。用户停止小说专项，该方向不继续。鸿蒙仍冻结。

### 05R9-C · 2026-12-17 01:10:39 · 历史片源标记
服务端新增 server/db/ltx.py 与 tests/test_ltx_sources.py，复用既有目录标签和数据库迁移入口，按文件名判定，资源库上不取媒体、不接入下载。多端候选 nine-ltx-filter 仅增加七处常用选项与原配色复用。额外核对 server/scraper/affix_learner.py 避免学习时剔除版本证据。旧标签只增补，不把标题、人名或文件夹误当成该文件的新版证据。

### 05R9-D · 2026-12-17 01:23:56 · 版本组合与升级边界独立复核
- Neon 高额度以脱敏摘要独立复核，要求核对同文件、叶名边界、刷新和回执卡住等风险，同意识别部分在前两类补测后交付。Codex 赞同并追加可播性和目录反例。旧判断复现原版在线导致离线 LTX 被列入。改为限定 LTX 那份文件。两条合成作品仅一条同时含 LTX 和中字，网页选择保存、重进、窄屏均一致。全量及增量分组、时间戳、断电回退、大小写和普通破解的反例通过。识别改动只读文件名。
- 上一批单条授权取回已核对，一次真实发送和一条回执，独立本地副本与原资源字节和摘要一致，外部进程已关闸。原队列与待核实摘要未变。版本升级留独立工作区，仅供合成联调，首发条件、回执丢失及停权仍需复核，不随识别功能启用。

### 05R9-E · 2026-12-17 01:27:05 · 隔离的版本核验候选
主线整合派生 codex/download-edition-check，自 d9eceba。服务端范围补充 server/downloads/upgrades.py 与 server/providers/base.py（按片源取已识别的标记）。只用合成库、测试插件、禁外发接收器。区分普通任务与经本人逐插件授权的目标版本，原订单、账号隔离和回执保护优先。个人规则、旧队列与提交权限均不进入本次部署。

### 05R9-F · 2026-12-17 01:35:17 · 文件名中的同版附加信息
初次离线演练发现旧标签规则漏掉片源中的帧率、插帧及带副本编号的字幕后缀。由同一文件的明确命名补充，沿用 server/db/ltx.py、server/db/canonical.py、server/providers/base.py 与 tests/test_ltx_sources.py 的既有范围。候选尚未上线。只重新验证片源标注、过滤显示、登记片源逐条迁移及恢复，不重复无关联的客户端打包。

### 05R10-A · 2026-12-17 01:46:58 · 本人隐藏与补选
- 已从获授权的协作会话核回新要求。开发主线维护 server/domains/{catalog_visibility,smart_groups,query_builder,search_stats_tier,personal_memory}.py、server/{api/v1,compat,ai,mcp} 相关片库读取、server/db/schema.py 及 tests/test_catalog_visibility.py。仅对本人收起指定的旧忽略且无片源的条目，可恢复，保留原始数据。新增真实片源必须自动重现。
- 主线维护 apps/web/src/components/{HiddenMetadata,LibraryFilters}.tsx、必要的片库入口与 API、私有组件静态准入及下载设置，Flutter 对应文件另登记。高额度 Neon 先在隔离副本实现 HiddenMetadata.tsx，主线适配和核验。版本接收继续在 codex/download-edition-check 工作区，额外预留 server/{downloads/providers,context,config}.py 和插件契约测试，个人配置仍独立。旧执行方和当前队列不接管。

### 05R10-B · 2026-12-17 01:58:02 · 限定任务与挂载预检
- 隔离联调追加 server/downloads/{dispatch,service,providers,upgrades,queue}.py、server/plugins/manager.py、server/db/schema.py、server/{context,config}.py、apps/web/src/{api/downloads,api/catalogMetadata,components/downloads/DownloadsPage,pages/LibraryPage,types/amane}、apps/mobile/lib/{widgets/download_center,core/api_client}.dart 与 tests/test_download_upgrade.py。仅批准目标、来源、接收器、协议和位置均匹配的任务可进入独立轮询，普通任务总开关保持原值，未绑定时等待个人选择。合成核验后再做部署。
- 本地部署工具需要在停止服务前验证每一个真实挂载子目录。旧环境根目录可用仍可发生子路径冻结，不能用空目录取代、回退到只读或因无法读取而删除条目。

### 05R10-C · 2026-12-17 02:10:47 · 多端看见已隐藏资料
移动端追加 apps/mobile/lib/{pages/library_page,widgets/hidden_metadata}.dart，使用原片库筛选和账号会话。网页按既有 trusted 宿主扩展 apps/web/src/components/plugins/SubscriptionReviewEntries.tsx，允许清单声明“选择后交给已授权的服务”，其余纯记录页面拒绝误切。复用原生对话框候选，避免首稿自行构造过多焦点处理。两人意见一致，真实资料和名单不出 NAS。

### 05R10-D · 2026-12-17 02:36:28 · 受限派送与跨端核验
- 05R9 已于 02:14:06 在 NAS 核对。访问中断约 34 分钟。停服前未验证每条已挂载路径的实际子目录，读到 FUSE 根并不代表子目录可用。恢复中未改挂载权限，未操作其他服务。后续切换前对所有绑定源做限时检查，再检查挂载稳定性与运行负载。有异常保留当前运行实例。
- 高额度 Neon 延用 library-stock 会话给出移动端恢复名单，主线补回登录会话、搜索竞争与末页恢复验证。独立复核建议明确补选等待与核实、保护长列表定位、核对服务可用性和切号缓存。主线已加入来源迟滞提示、授权状态、仅页面可见时等待下一轮的列表刷新、发送前再核对。私有页面由原负责人另行维护，按双方确认的可选入口接入。全量模式保留，实际窄屏测量未发现决定后偏移，暂不增加虚拟滚动复杂度。
- 网页窄屏、安卓隔离模拟器各自验证末页 31 → 30，重新搜索并检查片库重现。合成接收器实测页面先开下载中心，核验后卡片自动出现，连接设置及选定目录后原任务排队。只有受限的版本接收可用，公版不开启，旧任务不接管。

### 05R10-E · 2026-12-17 02:39:24 · 搜索交付缺项与本人接口登记
- 真实 NAS 与干净工作树缺少 server/data 下四张静态词典，繁简体关键词回归实际失败。已对照旧版生成器和出厂表，主线追加 server/search_tables/ 只带出厂资源及来源许可，统一 server/db/text_norm.py 和 server/domains/search_stats_tier.py 的路径，tests/test_keyword_search.py 加随包验证。不会把运行期 data 目录放开。
- 新增的两项隐藏管理为本人专属，补入 tools/mcp_permissions.json 与 tests/test_mcp_surface.py。助手没有新增权限。

### 05R10-F · 2026-12-17 03:02:04 · 正式实例与联合核验
- 内外入口、本人片库、补选、原只读历史与授权范围核对通过。正式环境无新回执。普通队列关闭，以后不得通过通用开关代替这次受限接收。演练数据独立清理，恢复脚本对有后续决定的数据库拒绝直接覆盖。
- 上批漏查挂载子目录，影响可用性。切换前实测绑定目标及其稳定性，脚本保留在本机运维目录。搜索词典随两种镜像和本机成品重新验证。新增的两个应用操作仅限本人，权限清单覆盖 834 个请求方法，助手工具数量保持 52。
- 52 项助手工具、队列范围与接收器职责收口于本轮。更换服务需重新确认授权和目录。没有启用通用自动接单，没有放行测试专用取回或改动播放内核。

### 05R11-A · 2026-12-17 08:07:28 · 顶部看进度，下载优先于旧脚本
- 本人从首页点顶部图标查看云端接收、存到本地的真实进度并做常用操作，再进完整中心。收起旧脚本为显式次选，不能随故障自动改投。接续 d3df5b2，先核旧 self 详情、入库与离线管理以及现有 S68–S90。S01–04 与 T06、T08 沿用专项。第二批按残留证据另记。
- 高额 Neon 通过 downloads-main 干净副本负责 apps/web/src/components/downloads/TransferPanel.tsx、后续受控候选，Codex 整合 apps/web/src/{App.tsx,api/downloads.ts,components/layout/AppShell.tsx,components/downloads/TransferEntry.tsx,components/downloads/DownloadsPage.tsx,components/PoolHandoff.tsx,pages/RadarPage.tsx,components/admin/PluginsMcpBackupPanels.tsx,components/admin/PluginFilters.tsx,pages/AdminConsolePage.tsx,components/admin/LocalCopyManager.tsx}。
- 主线负责 server/{api/v1/downloads.py,downloads/activity.py,downloads/service.py,downloads/queue.py,ingest/local_copies.py}、tools/mcp_permissions.json、tests/{test_download_activity.py,test_download_center.py,test_mcp_surface.py}，精简状态不连网盘、不按账号推断授权。涉及全局顶栏、返回、登录隔离、旧接收与派发界面，保留旧记录与执行范围，普通派发仍关闭，旧入口保留。移动端和新增范围接续登记。冻结鸿蒙、视觉小说及播放内核，不动并行修改。验收、交付、恢复按既有独立边界。

### 05R11-B · 2026-12-17 08:09:43 · 本人逐条确认
- 使用者允许本人以后逐条确认新任务，保留普通自动派发关闭与旧队列。仅接已授权的本人账号与明确来源，目录由本人选择。旧插件、历史条目、助手、旧客户端不能借用这份授权。授权撤回、接收服务换版、目录变化、来源撤回或回执不明均须查证，禁止猜测重发。变更前的所有记录不补签。
- Codex 增补 server/{db/schema.py,downloads/dispatch.py,downloads/selections.py,downloads/providers.py,downloads/upgrades.py}、tests/test_download_selection.py；沿用 A 的接口、旧入口整合与测试范围。新增仅本机操作员可配置的权限表和单条确认依据，独立旧库前后对账。Neon 接续 mobile-download，在独立脱敏环境出 apps/mobile/lib/{widgets/transfer_tray.dart,widgets/download_center.dart,pages/discover_page.dart} 候选，整合前先核实网页受控路径。无真实投递测试，不修改旧私有插件。
手动单条只允许现有订阅池受选资源，账号和目录按用户选择。顶部快捷暂停与重试要拒绝跨次操作，主线补 server/api/v1/local_copies.py 的可选代次检测，旧路径不强制升级。移动端新组件依此契约隔离制作。
05R11-C · 08:23 · 同一高额会话续作 apps/mobile/lib/core/api_client.dart、apps/mobile/lib/pages/discover_page.dart 与 widgets/download_center.dart 的单条下载、次级脚本和受限状态；主线核验接入点 pages/app_shell.dart 与 widgets/glass_kit.dart，优先现有公共顶栏。Neon 独立复核要求反测隐私键、过期操作、仅脚本、超六条与窄屏。主线确认初版快捷键阻断问题，改由顶栏区分全局隐私键。
05R11-C 补 · 五个常规页无共用固定顶栏，实际小范围接入 apps/mobile/lib/pages/{home_page,library_page,actors_page,discover_page,profile_page}.dart，沿用现有 ExperienceFocusBoundary，离开标签页不发重复查询。沉浸页不加浮层。测试位于 apps/mobile/test/transfer_tray_test.dart。

05R11-C 回验 · 08:41 · Android 下载入口、账号切换与转后台回归补 apps/mobile/test/download_center_test.dart。网页订阅批量动作同样按「更多方式」展开，收起不记忆脚本。Neon 对相邻短剧来源与已缓存内容入口另作独立脱敏复核。

05R11-D · 下载中心补齐真实使用，仍不做设备代登录、不改账号目录、不发实单。Neon 单一高额度延续 mobile-download 在独立副本准备 apps/mobile/lib/widgets/{download_services,download_center}.dart，主线负责校验、apps/mobile/test/download_services_test.dart 和真实入口验收。现有登录仅被动刷新，必须点击单一动作才远端请求；不可翻看旧登录或写入客户端凭据。网页顶栏极窄屏同步处理 apps/web/src/components/Tonight.tsx，不改变打开/清单行为；跟进 packages/api-schema/openapi-v1.json 受影响契约。复核采纳明确自动加入想看和收起脚本建议，保留已有批量手选能力，未采纳删除。

05R11-E · 08:56 · 清单 S56 当前实况触发。NAS 现有公开目录 97 部有图 49，分集源之一用 200 返回不可读数据，另一站图片入口漂移。Neon 独立只改 apps/web/src/components/media/DramaCatalog.tsx，Codex 后端 server/ingest/{drama_art,drama_catalog,drama_tracker,drama_library}.py、server/api/v1/short_dramas.py，核验 tests/test_drama_art.py 和已注册契约。只用现有合规图源、相同卡片的备用地址与本地已有图，不跨源猜图、不访问影片；可重试的只试所选单卡，已确认无普通图的保留剧名封面。

05R11-E 补 · 用户只同意给该实例一个来源加两个图源。现签名重写会替换维护者并影响以后更新，改用可撤回、绑定原站版本的本机批准。Codex server/plugins/{site_rules,site_covers}.py、server/api/v1/site_rules.py、tests/test_site_drama.py 与接口清单。管理页候选交 Neon apps/web/src/{api/siteRules.ts,components/admin/SiteRulesPanel.tsx}。只允许管理员主动检查且来自该源已识别的缺图卡，普通用户、MCP、任意地址、新版本和已暂停来源均不能隐式授权。公版内置和插件签名不改。

05R11-F · 09:04 · 本人明确确认专项核准版本随本批进 8780。codex/novel-craft @ 6e1a7e8a587461980c44e359d6463d6708155206 相对 d3df5b2 完整十文件原样合入，复用专项验证，整合前后逐文件核对。无额外生成、模型调用、文风微调或书架操作。另按新截图，apps/web/{dev,index}.html 统一使用纯品牌标签，验证直达 / 刷新和路由。鸿蒙冻结不变。

05R11-F 补 · 09:28 · 用户明确要求再合入 Neon 在上版基础上完成的视觉小说修订并优先交付到 NAS。主线核实实际差异仅 server/ai/{chapter_voice,novel,subtitles}.py，保留上次已并的其余内容。只接原修订，不替用户试写。入包锁定 73c2dfa 所对应的六个写作相关源文件。

05R11-G · 09:52 · 进入下一批隔离候选。将本人可补封面的同一入口延伸至共享移动端。只读网页验收路径和接口，Neon 仅编辑 apps/mobile/lib/pages/drama_catalog.dart，Codex 复核并补 apps/mobile/test/drama_catalog_test.dart。范围限已授权的来源与单卡补图，保留旧版与受限账号的原有入口，不能修改站点权限或增加网络源。旧安装包和已交付服务保留。鸿蒙继续停工。

05R11 回验汇总 · 09:54 · 高额 Neon 的 downloads-main、mobile-download、drama-covers 在各自隔离副本交付。按本轮范围吸收界面，主线保留逐条绑定、页签往返、隐私遮挡和拒绝过期请求。手机大字号窄屏把「本地保存」缩为可读标签图标。没有采纳按翻译文案推断传输状态的建议，只有实际收到的进度和速率决定进度条。移动系统测试环境与桌面隔离配置均已回收。服务端旧版、升级和回退均先在无外网、无媒体挂载、无调度的副本中核对。主线复核浏览器内外入口与本人顶栏流程。额外图源按站保留，遇到不可读内容或握手失败不放宽校验。真实新版书稿的版本标记已经出现，仅对账数量，不读取正文或另行请求。本人已有下载任务在切换完成后状态发生过变化，勿拿旧副本覆盖当前数据。鸿蒙未改。下一步为 05R11-G 的移动补图，暂不触及其他批次。

05R12 · 2026-12-17 10:02 · 用户经侧会话转达接收目录纠偏。先在主线隔离验收，不改实际任务、授权、账号和线上配置。读已备份的对应选片插件源码，仅在仓外合成库做入口核对，公开代码不带私有脚本、名单、服务或规则。任务来源、谁同意发送、首次入库还是补版本、资源版本证据、接收服务与保存目录分开判断。现有决定不能被规则升级为许可。目标版离线也防重。复用队列事实，目录变更不改发旧单，首次外部授权给出检查连接入口。开发登记 server/downloads/、server/api/v1/downloads.py、server/db/schema.py、server/ingest/pool.py、tests/test_download*.py、packages/api-schema/openapi-v1.json，必要时补插件 SDK 兼容。Neon 仅用脱敏公开源码，在隔离副本负责 apps/web/src/api/downloads.ts、apps/web/src/components/{PoolHandoff,downloads/*}.tsx、apps/mobile/lib/widgets/{download_center,download_services}.dart 及对应选择入口。主线对照合成服务、实机状态和端到端点击统一复核。

### 2026-12-18 17:47:29 香港 · 合入独立网页导航与个人标注优化

WEB-reconcile · 对照独立前端交接与现有网页，合入导航、设置分区、扩展、个人偏好与批注。再核全部源码与待交付副本，无漏项。复测 320/1280 菜单首尾、键盘进入与撤回、仅有一类内容、普通成员直达管理链接、原账号退出后重进与旧未归属批注。原生客户端安装另验。二次复核的未配对提示只代表当前服务器的状态，不把查看提示计入升级成功。日常服务已更新，保留原镜像和恢复点。
