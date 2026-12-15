# Changelog (Development Ledger)

All notable engineering changes to AVera are recorded here with exact completion timestamps.
User-facing release notes are maintained separately in `CHANGELOG.user.md`.

## [0.3.5-m3.5.1] - 2026-12-15 07:14:53

> 影响前序版本：网页和播放器把片段收藏与截帧、动图分开。章节新增收藏操作，片段精选可展开并按原版本核对。个人记录和查找纳入这些收藏。保留旧清单、按键和播放内核，未分版本的旧条目不自动猜。

**2026-12-16 03:10:55 · 连续交付 05R4-F · 按原版收藏章节与片段、回看及找回**

- 复现 07.05，原播放器仅有截帧与动图，片段清单与剧情章节没有直接入口。`apps/web/src/pages/PlayerPage.tsx:827,2597`、`DetailPage.tsx:802` 和 `MinePage.tsx:1009` 接入同一份私人收藏。多版本手选，原秒与版本分别核对。`apps/mobile/lib/pages/collections_tier_stats_pages.dart:635` 对齐回看及移出确认。鸿蒙沿用观影记录入口。
- `server/domains/personal_memory.py:207,265,328` 校验片库、章节边界、当前文件和账户。`server/db/schema.py:1695` 只加字段及索引。`server/ai/search_and_curate.py:924` 列表按可访问来源过滤。手动确认的文件不一致只失效该目录检查时间。未配置模型可用已有章节。关联服务回归 184/0，移动 78/0，安卓及鸿蒙签名包留存，未装真机。
- Windows 首启、双剪辑和两种窄屏方向，模拟延迟切片、无权限及错误回执无误跳。NAS 隔离样本单章 10.125–16.750 秒，5 次保存请求产生 3 条。第二版 12–24 秒回看实测 12.09 秒，解码色标 RGB 0,0,253。镜像回导，私有新旧双向，冒烟 157/0。03:10:07 真实服务启用，作品 17636、片源 14457、演员 2909、库 15、进度 120、评分 6、历史 34 和池 5745 一致。两媒体挂载读写，旧卷只读。内外入口 20/0。

> 影响前序版本：管理员在演员页发起的动态肖像制作改为后台分批执行，自动和手动任务分开控制。增加五项预热管理，章节策略只显示已有设置。保护手选、减弱动态与旧服务的同步入口，不调整播放参数。

**2026-12-16 02:36:19 · 连续交付 05R4-C · 演员肖像持续选取与预热管理**

- 复现。首次只抽少数本地片就报告整位演员无合适画面，离开页面看不到任务。只读核对反馈样本的 45 部作品，其中 30 部单人，37 条可用时长，32 条云端引用不进入本地采样。抽查四帧，两次超时、两次检出单人脸，不足以判定身份或真实命中率。未给真实演员换头像。
- 原因。`server/domains/discovery.py:2215,2553,2615` 原先先做封面和写真，再从靠前的少数演员里尝试几次；访问慢和取帧超时也占用这一轮。`server/media/live_portrait.py:49,161,347` 区分未取到、没把握与已有新选择，分批复用进度，避开云端、多人歧义，保留手选。完成、失败和取消时直接清编码中间件，启动时只收本服务过期临时文件。
- 改动。`server/domains/actor_warmup.py:61,168,279` 记录待办与近况，最多 48 项开放、自动最多占前 24 项并保留最近 24 条结果，繁忙让行。`server/compat/m35_compat.py:1124–1190` 提供管理员控制与即时状态，旧同步调用兼容。`apps/web/src/pages/ActorDetailPage.tsx:643,697` 和 `apps/web/src/components/admin/WarmupPanel.tsx:235,310` 保留失败和恢复操作，快速连点与迟到请求分开核验。Flutter 切账号后销毁旧面板，防止沿用旧身份结果。
- 验证。Windows 隔离 EXE 分别检查 2 部后暂停、完整退出、重启继续，最终检查 13 部无脸样本、62 帧，正确保留原图，临时样本已清。多个开关乱序返回后互不覆盖，断网保留可恢复信息，离页不再轮询。NAS 隔离浏览器宽 1420 与 390，演员和预热页 8 次任务操作、10 次开关均 200，章节设置未变。服务端相关回归 278 项、Flutter 67 项；安卓、鸿蒙安装包留存，未验真机。独立 NAS 首启、恢复、退回和再启 HTTP PASS 157 / FAIL 0，镜像导出后重新导入成功。
- 实装。应用资源第一次写时复制超时，续传同步完成 181931 项，10930502837 字节。02:34:33 新页面生效。冷热副本、退回旧版和开机验证，17636 作品、14453 片源、2909 演员、15 库、6 评分、34 历史、120 进度、2 收藏、5745 待处理，切换前后差异 0。两个媒体挂载保持读写，旧库只读。独立公网短连接出现两次 TLS 建连中断，保留首测 18/2；复用连接复测同一组断言，局域网和公网 HTTP PASS 20 / FAIL 0，脚本摘要 `ae3c911a14cc0d61`。本地成品 05R4-C 含恢复资料和合成实测图。

> 影响前序版本：沿图查找改为只用当前画面的依据，旧图与失效引用不参与。剧照墙按可见范围轮播已有预览，男性演员隐藏写真和衣橱，保留头像和作品。旧语义索引只读复用，未主动下载模型。自动匹配保留明确的字幕语言，原有字幕和个人选择不改。关闭服务时，增量巡检在本次读取结束后停止。

**2026-12-16 00:43:46 · 连续交付 05R4-V · 恢复本地语义换挡，让找相似、沿图探索和演员墙使用正在看的画面**

- 复现 → 旧相似度阈值几乎召回全库，图片沿用影片标签。旧索引有些指向已不在册的图片。动图再次出现会停在尾帧。硬件信息和下载按钮未形成实际推理，字幕在非默认来源取得日语后仍可能被保存成默认语言。
- 原因 → `server/ai/vision.py:950,2218,2389` 的分析、覆盖率及检索使用了不同依据。旧入口缺少片库范围，按作品聚合早于限定可用画面。`apps/web/src/components/ActorMotion.ts:102` 同一资源的浏览器解码状态在再次展示时被复用。
- 改动 → 从旧 self 迁入 `server/ai/siglip_engine.py:113,144,195`，按系统和容器可用内存、执行后端和实测速度回落 CPU 或轻量特征，按需装模型、校验摘要、取消清暂存，闲置卸载，不以轻量结果覆盖已有语义向量。`server/ai/still_index.py:64,175,234,297,338` 校对原图引用，消减共有背景偏差，限定相同的向量空间。`server/domains/still_exploration.py:106`、`server/api/v1/m3_router.py:539,696,714` 先按授权限定作品再找画面。`server/media/scene_art.py:119` 复用已有预览，三端按可见性节制播放。`server/ingest/pipeline.py:1151` 原生中文片源跳过外语匹配，`server/ai/subtitles.py:3029` 已知语言优先。
- 验证 → 独立 Windows 便携环境真实本地模型对中英文合成图文匹配 12/12。首轮两个已知语言与一处片库范围用例复现失败，修正后相关回归 57 项。实库只读重算 10,815 部有图，其中 2,792 部有可用拆解，14,183 张仍在册，10,592 张有语义索引。固定 1,943 对同片不同图只用作排序参考，前十二名 270 → 435，中位名次 248 → 83，不代表人工相似度。 原 self 源码为 224，NAS 已存 fp16 文件的哈希与 256 版本的发布清单相符，输入 224 实测 Reshape 失败，改用 256。`server/ai/siglip_engine.py:220,383` 按校验过的文件组设置图像尺寸，切换释放旧会话，两种模型分开记名。NAS 隔离旧模型只读 12/12、Windows DirectML 12/12，修订后相关回归 18 项。隔离 API 157/0，低内存 2.1 GB 隐藏下载，4.1 GB 可进确认再取消。独立浏览器验证窄屏、换图、无影片标签补位、静态、男演员、二次播放和退出。旧版私有库正反演练各 8/0。
- 更新中断时旧服务在网盘巡检启动后收到停止信号，50 秒后被强制终止。旧版自动恢复后，隔离复现 2 × 27 个空目录在第 2 个目录被检查后停止，旧版 64.43 秒，新版 0.45 秒，均自然退出并移除演练容器。`server/app.py:77`、`server/ingest/pipeline.py:1406,1489,1649`、`server/providers/local_dir.py:1234` 传递停止信号，保留已发现的任务及尚未完成的目录。中断场景三例先红后绿，关联回归 10 项。 首次部署未替换旧服务。第二次在空档切换，用时 31.39 秒，应用目录备份 181,914 份，全部计数一致。作品 17,636，片源 14,447，演员 2,909，片库 15，进度 120，候选 5,745。字幕 1,950，原有两份小说指纹一致，未追加模型试写。 内网核对成功，共用隧道曾在部署前返回 530，重连后长连接和逐次连接分别 20/0，期间公网有超时与 TLS 中断，未算作长期稳定。

> 影响前序版本：自动寻字和巡检不接受只靠文件名过线的结果，批量和手选复用同一套正文评分。保留已有字幕、手动选择、原有写回权限与停续进度。订阅池的历史来源按证据展示，原记录未改写。管理页分开下载工具、插件与 AI 授权，旧链接保留。

**2026-12-15 23:44:53 · 连续交付 05R4-B · 先核对字幕正文，分清订阅来源、交付与外部授权**

- 复现 → 同片两个文件，旧自动路径按文件名先入为主，短稿会抢在完整稿前面。旧来源名本地化后，5,043 条订阅池线索看起来像手动添加。管理页把几种不同权限和交付状态混排。
- 原因 → `server/ai/subtitles.py:1250,3669` 直接取元信息排序，原手选独有正文核查。`server/ingest/pool.py:258,723` 缺少历史映射。下载交付之前未明确由哪条链接、哪一个工具接收，授权难以单项撤回。
- 改动 → `server/ai/subtitles.py:2800,2849,2884` 复用旧 self 的 40% 匹配、60% 正文计分，最多核对前 14 个位置，重复引用只读一次，自动跳过错号、读不到正文或没有时间轴的候选。复用获选字节，`:2610,2628,2645` 保证失败和暂停只清自己创建的文件，重启清理过期暂存，不删除已有共享字幕。`server/ingest/pool_sources.py:63` 只读对账。`server/ingest/source_clues.py:164`、`server/plugins/available/download_bridge/plugin.py:43`、`apps/web/src/components/PoolHandoff.tsx:17` 确认单一目标与线索，超时不自动重发，接收不等于入库。`server/auth.py:1092`、`server/api/v1/router.py:735`、`apps/web/src/components/admin/ExternalAccess.tsx:76` 只管理自己发出的授权。
- 验证 → 订阅/接收/权限和字幕相关首轮 43 项，字幕最终 24 项。断网独立环境接口 157/0，NAS 测试片复走手选、新片与批量，短稿 60、完整稿 93，自动两条路径均为 93，4 次读取后只保留 1 份共用胜出文件，暂存 0。浏览器实测来源翻页、同文件条件、模拟接收端单条交付、撤销试验授权与 390 窄屏。历史 4,254 条原链接和 216 条同内容标识及大小可回溯，573 条待核实。 隔离回退演练完成，等两座新库入库结束后重新同步 181,818 份应用资产。实库切换前后 17,636 条作品、14,445 条片源、15 座库、5,068 条待审和 120 条播放进度一致。服务内 8/0，公网首轮脚本和权限请求超时，单测主页与脚本正常，重新完整核验内外网 20/0，旧服务及隧道未重启。小说两稿摘要未变。

> 影响前序版本：保留已存两稿、现有分章和单章换视角。只有主动新写或重写使用原风格与补齐的片中依据，素材多时输入用量可能增加。

**2026-12-15 21:43:37 · 连续交付 05R4-Z · 恢复原写法与原片上下文**

- 复现 → 同一片源两稿对照，新稿分章给正文的原字幕只覆盖 144/889 条，缺少原片简介，过短的标题限制和硬性对词也干扰正常改写。单独获准的一次外部试写未形成可读稿，没有保存原始回复，不能据此判定具体失败原因。未再调用模型，已清理空试验目录。
- 改动 → 对照 `9aeac11` 真实源码恢复 `server/ai/novel.py:92,126` 原写法，`:408,504,550` 做跨章时空、称谓、知情范围和意象检查，保留呼应，模糊对白间接处理，详略跟随场景。`server/ai/subtitles.py:1840,1871` 与 `server/ai/novel_source.py:27` 依字幕指纹与时间范围提供原片依据，未命中不借用别的版本。按原分章写，显式给对章号的单章可接回，不用逐字照录梗概证明情节。
- 验证 → 专项 71 项，断网独立环境 157/0，浏览器用自制片和模拟回复检查整本与换视角。实际只读核对同片 889/889 条有序送入构造阶段，两稿指纹不变。未用第二次外部试写验收文笔。副本前进和回退等量，运行中 21:37:59 切换后影片 15,217、片源 12,024、演员 2,891 不变，双媒体读写。两轮主站连接失败，其间 AVera 入口正常，独立复查主站两次 200 后再全量复核内外网 20/0。

> 影响前序版本：按用户确认将三个阅读端的同幕对读换成当前稿单章换视角，长篇新写不再以 10 章为目标。已存稿无自动重分、补写或计费，原有短篇速览与双稿轮换不变。保留旧客户端对读接口。

**2026-12-15 20:38:44 · 连续交付 05R4-W · 原片分章、全书纠错和个人单章视角**

- 复现与依据。self-3.0.1.0 `extensions/public/plot_chapters/server_ext.py:3511` 及本次改前 `server/ai/subtitles.py:213` 在拆解后按同类最短跨度合并。真实库 9,737 部的最新有效拆解中，7,395 部超过 10 幕，旧规则将其中 7,212 部压到 10 章。此为规则回放，不是已写作品计数。原片 123,564 幕中不足半分钟仅 1,188 幕。按用户追加的设计问题，以已确认的剧情拆解为事实依据，编辑分配轻重、时序和讲述者，传输分批独立于分章。`server/ai/subtitles.py:1830` 全部原片幕一一扩写，按原片号与阅读序号分别定位，不截断长篇导入尾章。短暂转折也可慢写，过场顺着上章续写。
- 用户遇到缺章/重号、整本一个视角。原先唯一校验点一次拒绝全稿。`server/ai/novel.py:130,188,241` 回收完整行、消除等价重复、识别完整批内相对序号，从原事件补提纲，交织版本只在有信息增量的转折调整讲述者。`server/ai/subtitles.py:2041` 带章节槽位，按邻章落点只补坏章，每章一次且全书最多四次，仍缺则整本不换稿。保留 `server/ai/novel.py:113` 终稿完整性校验，不重试网络拒绝，不用梗概冒充正文。测试包含 1、3、7、10、11、12、16、18、22、24、27 章和稀疏编号。实际案例两套拆解（12 / 16 幕）隔离注入六类应答，缺中章 / 冲突 / 丢尾各补一，完整相对号 / 零基 / 相同重复零补，未代用户调用模型。
- `server/db/schema.py:1677` 用户库 21 单独存稿号、账号、章节、视角与选择。`server/ai/chapter_voice.py:130,178,212` 取当前稿原文和实际邻章衔接，检查人称、日期、照抄和串章，提交前复核稿号与选择，按双稿轮换清理。`server/compat/m35_compat.py:627` 明确请求才写新视角，重读与切回只读已存成果，导出跟随个人阅读。`apps/web/src/components/StoryReadings.tsx:29`、`apps/harmony/entry/src/main/ets/pages/StoryModePage.ets:783`、`apps/mobile/lib/pages/detail_page.dart:1805` 统一章内操作，读上一稿原貌。
- Windows 成品和 NAS 断网隔离副本实走自制影片的选择、写作、前后章、错时回退、切回、重开、HTML、读上一稿，整本 12 章故意单讲述者并缺第五章，验证仅补第五章后保存并回看旧稿。模型应答为自建回环测试服务。NAS 接口 PASS 157 / FAIL 0，Android、鸿蒙均出包，未装机。 旧版回退及冷备对账完成，20:37:46 实际 8780 启动检查 8 项，内外网 HTTP PASS 20 / FAIL 0，同包 7a0423c007eef52a。挂载两读写三只读，15,217 部、12,023 片源、2,891 演员，前后稿内容校验未变。

> 影响前序版本：普通搜索不再因命中少或有模型而自动放宽或联想。按描述找先查本地，另点细读才将本句发送给已配置的模型。继续保留范围、筛选、历史和显式放宽。

**2026-12-15 20:04:34 · 连续交付 05R4-S · 普通搜索、按描述找与三端选择**

- 复现　自用库「桃乃木 身代」严格查交集仅 1 部，旧入口自动放宽后 126 部。旧描述检索 19,456 ms 返回 108 部，目标不在前 36。自然句 19,689 ms 返回 0 部。原始片名经翻译为「替身」，原字仍在系列信息中。
- 原因　`apps/web/src/components/overlays/GlobalOverlays.tsx:304` 旧分支遇到少量命中会重搜，鸿蒙又把可选模型就绪当作模式偏好。检索原来拼接多个字段，且按描述找对每项都重复遍历全库，多段证据会错误相加。
- 改动　按旧 self 的 SearchPage 与 vision/server_ext.py 实码保留可撤条件、明确取交集、同幕/同图的证据和章节跳转。`server/domains/query_builder.py:1021`、`server/domains/keyword.py:86` 对齐词法和别名，`server/ai/intent.py:129`、`server/ai/retrieval.py:236` 按权限取演员、年份、排除、同一版本、剧情与画面。`apps/mobile/lib/pages/discover_page.dart:179`、`apps/harmony/entry/src/main/ets/pages/SearchPage.ets:1213` 对齐主动选择。
- 验证　独立 NAS 新装色卡从注册到搜索、撤销、翻页、影片详情已走通。独立镜像 HTTP PASS 157 / FAIL 0，新旧两次副本各 8 项，LAN 与公网 PASS 20 / FAIL 0。20:03:13 切换，15,217 部、12,023 片源、2,891 演员及用户数据计数无差异，当前稿与前稿各 10 章不变，两媒体挂载读写，旧库只读。
- 已部署代码、独立只读连接复测，上述交集 1 部，手动放宽 126 部，自然句仅 1 部。索引冷建首次 2,463 ms，预热后该自然句 38 ms，复查「桃乃木 身代」描述 14 ms。均为后端测量，跳过向量服务，不是浏览器计时。成品 05R4-S 含 NAS 回退、Windows 新装及两移动包，真机未验，额外模型仅隔离替身。

> 影响前序版本：「完整小说」更名为「交织叙事」。新写的单视角也按长篇创作，篇幅与用量可能增加。新稿写完整才替换，每种写法只保留当前及上一稿。速览、已保存文字与影片播放不变。大纲默认沿用正文方案，可自行指定另一套已配置的方案。

**2026-12-15 19:19:59 · 连续交付 05R4-N · 交织叙事、正文衔接与可回读的两份稿件**

- 复现　同名模型的两次历史导出前四章从 1753 字降到 1353 字，后六章近乎等长。两稿都有最后一天之后倒退。单视角旧写法逐场短改。无法由别名判断上游权重是否更换。
- 原因　`server/ai/subtitles.py:1852` 合场后以稀疏编号对接连续大纲，原先缺章静默回填，章间缺少事实和叙述承接。`server/ai/novel.py:112` 起按原时段聚拢对白，保留原时标，单独生成连续章号。建立人物、时序与各章目的，分批传承已写的结尾、时间、称谓、用过的意象。新版本遇到缺章、视角错误或循环退化时停止，保留可读稿，不能保证每句文笔或时间逻辑。
- 改动　`server/ai/llm_core.py:97` 大纲跟随正文，高级配置才分开。`server/ai/story_jobs.py:53` 合并重复请求，`server/ai/story_shelf.py:108` 和 `server/ai/subtitles.py:2158` 按修订号保护换稿、独立导出与时间交集对读，`apps/web/src/pages/StoryModePage.tsx:166` 接入。移动端同步长稿与轮询，保留旧接口离线复用。按用户确认单独追加一份历史稿，校验现稿不变，原三种写法未改，逐章一对一 10/10，未新增模型调用。
- 验证　早期回归 602 项中离线再次读取误报未缓存，`server/ai/subtitles.py:2237` 更正后相关 38 项通过。真实小模型合成样本仍见大纲字段错误，能拦住并保留旧稿，禁止据此宣称文笔验收。隔离 NAS 用本地应答端核对单、双配置各 1 次规划与 2 次续写，切换、导出、失败与窄屏留图。Windows 冷启、双安装包产物、NAS 镜像及恢复演练留存。NAS 冷备后切换，目录 15217、片源 12022、演员 2891 不变，内部 8/0、内外网匿名 20/0；两媒体卷可写，三处旧库只读。未向外部模型发稿、未装用户手机、未替用户登录。

> 影响前序版本：首页分开海报与预览，分类入口放大，片库大类和分组并排，常规后退合并，快捷加入面向今晚候选。稍后记录、标签归属、老分组条件、未拥有作品与原始文件均保留。指定文件须管理员核对。

**2026-12-15 18:03:52 · 连续交付 05R4-A · 首屏、片库、今晚候选、动态和评分**

- 复现 → 首页资料小，动图跳帧，初次进片库与二级页慢。原因 → 预览与左侧争用空间，初次读数据落在导航后。改动 → `apps/web/src/components/home/HeroPreview.tsx:29`、`server/media/hero_preview.py:34` 选择本地来源并限量生成带版本的短片，独立海报与静态选择。`apps/web/src/api/warmRoutes.ts:51,101` 同账户轻量预读和悬停预读，保留低流量退路。验证 → NAS 隔离 Chromium 播完 960×540、8 秒，窄屏可切换。Windows 浏览器从首页进入片库和演员、点进详情，分类 320–1440 八种宽度与六种内容均检查。
- 复现 → 加号后看不到无片源条目，筛选与分组不同步。原因 → 候选过滤无来源，部分条件未进入分组计算。改动 → `server/domains/library_traits.py:20,44,63` 与片库及分组统一计算。`apps/web/src/components/SourceFinder.tsx:107,152`、`server/domains/source_assignment.py:60,80` 复用找资源，按文件原归属校验指定和撤销，扫描保留手工关联。验证 → 无片源条目加进今晚、本地七份文件筛选、指定再撤销，旧评分不变，动态读标记 3→2→0，评分按时间与分数排列。真实旧库文件只读核总量。
- 首次打开 → Windows 空库无模型，185 个混乱命名测试文件，2.47 秒可见 17 项，21.41 秒 185 项齐全。属于本机样本。NAS 隔离版 HTTP PASS 157 / FAIL 0，镜像导回校验与升降副本通过，181149 项应用资产及数据库、插件均有备份。17:57:31 运行态核对完成，15217 影片、12020 片源、2891 演员，前后计数差异为空。媒体两处读写，历史三处只读。运行核查 8/0，内外入口 HTTP PASS 20 / FAIL 0，未使用真实账号写入。留存的 Windows 与 NAS 包含本机既有 Web 改动，干净源码另行编译。

> 影响前序版本：管理端插件区与热门短剧多了站点规则和就地修复入口。个人榜单可以单独重试、换址和撤回。部分站点出错时继续展示可用结果。内置地址、既有开关和追更默认不变。管理员主动确认的公共规则对全服相应用途生效，授权连接不随站点迁移。

**2026-12-15 16:13:21 · 连续交付 05R3 · 站点适配、独立分发与本机回退**

- 复现 → 公开目录和查询地址分散在各读取器，网站变动需要更新程序，旧分集链接不能直接套用新路径。原因 → 来源身份、请求地址与页面识别绑定。改动 → `server/plugins/site_adapters.py:65,112,153`、`server/plugins/site_defaults.json:1` 保留原读取器，以 39 项内置声明关联公共站点。支持按应用实例使用新域名、固定路径与指定页面标记，六种短剧布局允许兼容的新来源。`server/ingest/drama_catalog.py:306,320,341` 按来源与分集身份定位，旧行延迟补齐。未知布局、变更剧名和分集不符时保留旧记录。验证 → 受控迁域、换路径、改页面、追加来源、旧请求返回、停用与恢复、跨账号和未读保留。
- 更新 → `server/plugins/site_updates.py:60,75,115,123` 与 `server/plugins/site_rules.py:358,433,470,510,549` 实现 Ed25519 数据声明、维护者绑定、版本单调检查、离线文件、服务器本地目录、显式 HTTPS 订阅及独立试读。通常 12 小时检查，异常约 1 小时重试，不自动安装。`server/api/v1/site_rules.py:46` 仅供管理员，旧服务缺能力时前端保留原路径。`tools/site_pack.py:42,57,93` 支持基于前次签名包递增版本与按站合并，禁止覆盖旧文件。独立工具实测签发、复核、单项更新、兄弟项保留、篡改和重号拒绝。交付不含私钥，未上线公共订阅。
- 扩展 → `server/scraper/mirrors.py:107`、`server/ai/search_and_curate.py:1279`、`server/ingest/sniffer.py:585`、`server/ai/subtitle_providers.py:420` 与演员、站外发现、公开图片、预告、动画资料等读取路径共享已核对的公共地址。嗅探来源可分别返回结果和重试。保留显式自定义镜像，授权服务和签名媒体不参与迁移。`server/ingest/short_dramas.py:484,524` 将个人榜单独立重试、试读和 10 分钟内撤回限定在当前账号与来源。
- 复现 → 小屏展开靠下条目时错误提示远离当前操作，部分按钮被底栏盖住。原因 → 反馈挂在整页顶部，切换分类会重建横滚区域。改动 → `apps/web/src/components/admin/SiteRulesPanel.tsx:26,71,108,254` 定位当前动作与反馈，安卓和鸿蒙分类换行，三端「已调整」按已做出的决定筛选。验证 → 浏览器 320/390/768/1440 宽试读与确认按钮可点击，手机模拟器切筛选、导入、跨端变更和撤回。桌面、APK、HAP 原播放库比对一致。
- 复现 → 重新使用前版仍显示撤回，损坏的订阅、旧规则与旧分页会影响启动或退回。原因 → 双向切换共用提示，旧版和现用版共用加载结果，回退假设缓存完好。改动 → `server/plugins/site_rules.py:38,47,187,260,510` 单独校验当前版本、历史和订阅，旧缓存不可用时仍能就地切换，明确反馈版本和暂停状态。验证 → 回归先复现再修正。NAS 临时实例安装后重启并隔断外网，浏览器重新登录验证 v2 → v1 → v2，原功能仍未开启。
- 本机与整合 → 服务端 572 项通过，按用户此前要求排除旧双版本弹幕用例。Flutter 57 项通过，静态分析保留 SDK 的 Material 弃用提示。干净源码和保留本机既有五处网页变动的两套构建分别完成真实界面操作。Windows 两个便携包均独立启动、核对公开样本、启用及撤回后退出。交付包保留本机体验，其他会话的改动未纳入提交。移动端为模拟器证据，未据此宣称真机与 iOS 验收。
- NAS → 本轮 14:55:29、15:45:36 分别交付独立规则与小屏修订，最终 16:04:12 切换含配置隔离与反馈修正的成品。各次切换前留存恢复点。最终镜像离线导回身份一致，隔离实例恢复流程 HTTP 157/0、公开目录 119/0、签名规则 69/0（后两项含 87 与 20 次状态轮询）。六个来源首批共 92 条，翻页后 137 条，四个分集站各核对一部。另一次撤回后保留 92 条。冷备和副本升降演练后，实际服务切换前后记录数无差异，6 个来源、92 条、2 条追更，媒体双读写、旧三处只读。运行内核对 8/0，入口 HTTP 20/0，局域网和公网实屏仅核对未登录入口。实际服务只读试读两项候选，未代用户启用。未验证外站播放和所有站点的实际迁域。

> 影响前序版本：保留短剧原有查新、手动来源与个人动态，补上管理员按失败来源、较早一页和单剧核对的入口。停用来源仍能看旧记录，不再提供失效跳转。发现页图片失败可补位，Android 抽卡回到现有剧照服务，抽样按账号可见片库限制。首次授权、旧接口、播放器与首页布局保持不变。

**2026-12-15 12:53:02 · 连续交付 05R2 · 来源失效不拖累其他内容**

- 复现 → 来源撤下后，已有追更导致整页读取中断。单站出错时「查新」还要同时访问六个目录。原因 → 仍用当前站点表强索引旧记录，目录、翻页和单剧缺少各自的恢复方式。改动 → `server/ingest/drama_tracker.py:66,257,279,459` 隔离停用来源，保存原集号和未读，按目标重试并限制重复提交。`server/ingest/drama_catalog.py:118,297` 区分找不到、要求跳转和访问受限，支持易变路径的来源仅以同站、同作品标识和同名核对，不自动接受跳转。实测 → 旧剧仍可查看或取消追更，同名候选只作参考。按页复查不重置其他游标，停止更新与取消追更后的迟到结果不回写。
- 复现 → 发现页有缺图，整批六张不可用时移除一张会重新挂载余项，最多发出 21 次请求。原因 → URL 失效未处理，过滤后以新序号识别原卡片。改动 → `apps/web/src/pages/DiscoverPage.tsx:139,241` 按原位置保留卡片，候选与点击对象整体替换。实测 → 四档宽度各 22 张图可见，六格齐备，整批失败只发出六次图片请求，同地址恢复可重抽。没有放宽图片访问范围。
- 复现 → Flutter 抽卡请求了不存在的地址，剧照只返回用于旧端跳转的数字标识。改动 → `apps/mobile/lib/pages/library_page.dart:333,377` 按所选片库抽取，使用原比例，旧服务点按时用条目编号回查。`server/domains/media_experience.py:1320` 抽样前应用库授权，并补充稳定作品标识。实测 → 同番号不同作品、双库版本、受限账号、切库乱序、整批失败、暂时断网和旧服务分别复测。安装包已从媒体库点图进入所属影片并切换到指定库。
- NAS 隔离环境首次、复制、恢复和重启 HTTP 157/0，离线镜像重新载入后同组 157/0。真实站点隔离核对 HTTP 137/0（含异步轮询），四个分集目录首批 72 条，追加三页后 137 条，另有两张参考表各 10 条。单站模拟故障后连原站恢复 24 条，其他五个目录状态不变。网页独立验证旧页恢复、单剧四个链接未变和两部未读不变。链接可核对不代表视频可播放。
- 12:43:52 在 NAS 实际入口切换完成。冷备、同版本副本升级与反向退回都已核对。切换前后对账无差异。运行容器检查 8/0，内外入口 HTTP 18/0，网页资源与实包一致。两处主媒体挂载读写、三个旧目录只读，各库原偏好不变。此前版和原始冷备均保留。图文实测、站外维护方案与更新提案随本地成品归档。实测边界见[交付登记](docs/ai-context/acks/web-delivery.md)。

> 影响前序版本：经用户明确授权将本次成品切换至 NAS 实际入口。首页保留双栏并改为完整画幅，已保存的年份条件作用于分组，旧数据按原规则重算。管理员首次主动启用后可查看公开短剧目录，追更按账号记录。保留原自选来源、手动例外、媒体库开关、各端播放器参数和既有外部网络授权。

**2026-12-15 11:44:07 · 连续交付 05R · 公开分集、完整画面与年份分组**

- 发现、个人动态与后台复查接到同一批记录。四个分集目录和两个黄果参考目录分开，读取不访问外站，首次启用由管理员明确决定。仅前往原始页面。上次少集或掉榜不清追更，补集与已读跟随本人。保留旧导入入口。
- 修复片库年份只在网页生效的问题。复用同一上下限和未知年份语义，派生分组按原成员收窄，手工增删保留。20 部样本限制 2019–2021，修订前预览仍为 20，修订后新旧分组、首页和重开均为 3。目录库升级提供一致回退演练。
- 首页保留海报、首帧前的静态图与下方的继续观看。按 704×480 等实样补足非宽屏四边，网页包引用随内容变更，核对真实入口和子路径的脚本及样式。字幕自动检索按批次记录已处理项，显式取消不重启。
- 11:13:12 切入完整画幅，切换前演练原版与前一版恢复。NAS 实例、实际网页和反代内容对照，隔离镜像导出再载入后重验。归档 Windows 本机服务、桌面、NAS、Android 与鸿蒙，含 60 张非私密实屏及单独的自动更新交互提案。移动端按模拟器记录，未用窄屏网页代替真机。校验见研发交接。

> 影响前序版本：按用户对网页版的实测意见，将首页、网红、桥段、剧照、演员肖像、个人标签与短剧同步到有对应入口的客户端。调整窄屏工具的排布、无图时的提示与分版续播，保留已选图片、普通标签、已有记录和播放器内核设置。来源仍由本人添加或启用，移走一个榜的结果不影响已留的集。只保留本机体验包和回退点，不覆盖正在使用的旧服务。

**2026-12-15 07:14:53 · 连续交付 05 · 在不同设备找回同一部作品**

- 原生端按旧项目实码迁入，沿用原控件和不同屏幕的交互。apps/harmony/entry/src/main/ets/view/HeroBanner.ets:35 与 apps/mobile/lib/pages/home_page.dart:42 对齐预览、海报、续播、当前可见项目及动静偏好。Web 与桌面共用 apps/web/src/pages/HomePage.tsx:431。原先后绘制的工具栏拦截今日动态，窄屏打开挑片范围左边越界 11 像素。把动态和其余工具放入同一行自适应换行，320 至 1366 像素八种宽度实际点开、关闭、切画幅、筛选、换一批都成功。慢图期间竖海报与静态横图同时可见。新自动预览单次 96 帧、约 8 秒，实屏无亮度滤镜，续播在下方。
- 桥段无可用剧照、同片有两份剪辑时原本会请求无法确定的帧。server/media/scene_art.py:154 按当前页批量筛选可用来源。server/api/v1/router.py:2213 保留旧库无时间码的作品缩略图路径，使用单独的横向图片选择，不以海报补位。保留有图的时点、原句和双版本选择。受控样片在三端的同一条桥段显示 18 秒，网页点第二个按钮实播 18.8 秒。演员剧照六张可用，滑入时只动一张，滑出与减少动态都是零张。
- 演员图片。server/media/live_portrait.py:294 在本地作品间交错取样，一轮至多 12 部、24 个画面，重试继续查看其它候选。server/domains/discovery.py:1256 为无照片的动态肖像提供同源静帧，不改用户选图或身份参照。NAS 只读对照 20 部、解码 238 帧，固定取样下有合格尺寸与清晰度候选的作品从 7 部到 10 部，不能推算真实演员识别率。两组绘制人物样片分别在第七部、第十三部才出现可用画面。前者一次找到，后者重启服务后重试也能接着找。实包主动生成和换一帧均为 300×400、29 帧且结果不同，关闭后静态仍在。
- Web 演员页复现 390 像素页面内容宽 522、旧肖像返回时给下一位演员发成功提示并打开原来关闭的动态、慢图下空白、肖像失败导致暂停剧照反而继续请求。apps/web/src/pages/ActorDetailPage.tsx:607、:816、:846、:1206 按提交时演员刷新缓存，只在原页面处理开关与提示，底图保留、失败可重试、无图可见首字和授权按钮，参演筛选局部换行。实测下一位演员可用、静态偏好不变、错误图不影响剧照按钮，减少动态零自动请求，手动打开一次后切人复位。鸿蒙与 Flutter 沿原页面只更新对应人物。
- 个人记录与到达。apps/harmony/entry/src/main/ets/pages/MyMemoriesPage.ets:203 和 apps/mobile/lib/pages/my_memories_page.dart:232 保留原历史入口并按本人搜索，返回原版时点。apps/harmony/entry/src/main/ets/pages/ArrivalsPage.ets:104 区分今日、未读和未查完。实测同库个人标签先有两部，鸿蒙移走一部，网页重进只余另一部，普通标签不混入。三端找回同一条车站笔记。片库网红三图组合、无图按名字打开，保留站外热榜。
- 短剧来源。server/ingest/sniffer.py:335、server/ingest/short_dramas.py:316、:437 修复一份榜挤掉另一份、剧集编号和榜名丢失、移除一份清掉另一份的问题。用两种榜单、两路索引验证同一集去重、不同集和版本分开、关注与保留独立、单一来源失败保留之前读到的结果。Android 移走其中一个索引，网页只余另一个榜名和名次，鸿蒙手动更新已启用的索引后网页两集仍已保存。三路公开短片 RSS 读入 10、10、40 条，刷新后关注不丢，无排名不造名次，没有自动取视频。未预设第三方成人站，未验真实成人榜单。
- 迁入和保存。server/media/managed_paths.py:20 把随资料复制的受管图片指向新目录，恢复桌面首页原有六处破图。server/media/ffmpeg_guard.py:105、server/media/fingerprint.py:217 针对 Windows 后台封面和预览帧采用允许移动的同一只读文件，发布前确认输入未换，旧工具仍可回退路径读取。实测受控 HTTP 保存 48,099,813 字节，一次传输，重复合并。断源后在全新浏览器实播首中尾、约 46 秒续播、四星与收藏保留。后台开始取帧后移动副本可成功，重扫显示暂停与检查目标磁盘，不误报仍可用。
- 同一部短版和长版。apps/harmony/entry/src/main/ets/common/EditionProgress.ets:122 按文件匹配，apps/mobile/lib/pages/player_page.dart:200 避免建播放窗口时覆盖历史。Android 模拟器经后台、前台、暂停、返回和重新播放四轮，长版 22.5 秒，短版 54.9 秒。桌面原生播放器接长版，网页再续至 25 秒，新包解压后桌面再次续至 27 秒。实屏长版 24.750、26.333 秒，短版仍为 54.9。跨端重入刷新，按原关键帧附近起播。未改内核、探测和代理参数。
- 成品与恢复。Windows 便携服务解压 2540 项，桌面版单独打包解压试用。真实 NAS 隔离网络、只读影片，离线镜像 15 层重新导入。Windows、NAS 导出前、重导后各 HTTP PASS 117 / FAIL 0。旧卷 18.25 秒红帧，独立副本 41.50 秒蓝帧，临时卷清理，既有服务不变。重导后的 NAS 浏览器复核映射、首用、进入影片，另从绘制人物生成肖像、暂停和重进。Windows 便携版、桌面客户端、NAS使用同批网页，保留本地原有弹幕草稿，另用无草稿的主线实际验证。服务端 477 项通过，按用户要求不验弹幕。此为可恢复的本机体验，非正式发布。
- 边界与证据。未授权账号读取动态肖像、读取静帧、生成和移除均为 403。可见账号移除动态后，手选头像跨重启仍在。三端同页截图、首次使用、空数据、路径无效、超时与图片失败记录随附于本机使用说明。最终体验包从新目录解压后再做 Windows 首用、复制、切回，HTTP PASS 117 / FAIL 0，六份输入内容不变。Android 模拟器两次后台无响应的堆栈均指向图形队列，调整模拟器后通过，不能据此放行真机。鸿蒙 ARM 授权设备在留存后于 07:21:37 确认首次安装成功，版本一致，未唤醒或启动。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-15 00:55:00)

> 影响前序版本：按用户实测授权，Web 首页媒体与文字、续播分区，新自动宽幅预览播放一次。片库网红优先作品拼图，桥段移除重复入口，剧照不再用坏图或占位图填充。个人标签单列。发现新增多源短剧。Windows 与 Docker 根据实际服务端给出路径指引。旧目录、手选宽图、播放器内核以及未能判断来源的历史记录保留。

**2026-12-15 00:55:00 · 连续交付 04R · 首页观赏、短剧发现和个人标签**

- 首页复现短循环、画面压暗及续播遮挡。apps/web/src/pages/HomePage.tsx:607 分开常驻画幅、竖海报、信息和续播。server/media/live_portrait.py:623 将新自动宽幅升级为独立版本，实测 768×432、96 帧、单次约 8 秒。延迟加载、切静态、320/390/768/1440 像素有续播时实际检查亮度、图层、位置，旧手选不替换。
- 演员与桥段。server/media/portrait_verify.py:116 修正横片黑边误按网页截图筛掉的问题。多部作品交错采样、短片与重试错开，区分读取失败、模型不可用和本轮未命中。保留身份与单脸质量门槛。server/media/scene_art.py:44 校验文件、占位图与尺寸，按唯一版本取桥段图，使用可用横图回退。实包六张剧照可见时一处运动，离屏和减弱动态时均为零。真实演员命中率待验。
- 个人标签按账号、作品和来源保存，移除后增量迁入不复活。历史已混写时仅按原始来源和锁校正。server/ingest/short_dramas.py:294 复用用户启用的来源和插件，聚合同剧多集、多版、按本人留在订阅池。两份样本榜单加两路测试插件验证，多次嗅探仍能找到。未自动联网找源。
- server/providers/install_paths.py:17 按服务端环境区分本机、共享位置和容器挂载。退出时中断下一轮字幕任务，夜间复现耗时从 108.4 秒降至 3.8 秒，切换回放测得停止约 1.27 到 11.15 秒。Windows 压缩包全量 2539 个文件核对，旧资料切换五次恢复进度、评分独立。
- NAS 本地 amd64 离线归档经导入恢复、只读媒体重放、同浏览器配置和详情验证。恢复前后各 HTTP PASS 117 / FAIL 0。副本 41.50 秒蓝、原卷 18.25 秒红，临时卷清理，旧服务不变。网页含本机原先未提交的弹幕草稿，另以干净主线前端复测关键入口。服务端 449 项通过，按用户要求不测弹幕。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 22:16:16)

> 影响前序版本：原有详情与我的在有本人记录时才增加入口。图片查看器只在有依据时提供沿图探索，章节版本不明时先选片源。多清单按实际增删保存，截帧与回看分开版本。冲突时保留笔记草稿，窄屏只补截帧与收起，播放内核和侧栏默认不动。Windows 可按住 Shift 在另一目录并排启动，不改变普通打开方式。

**2026-12-14 22:16:16 · 连续交付 04 · 探索与个人记录**

- 参照 self 版旧收藏、手工封面与截帧源码。server/db/migrate_v3.py:1250 起把旧文件标识按作品及实际位置对证，保留未匹配项。旧图片曾被复制到 actors 却只在 photos 查找，server/domains/media_experience.py:218 与现有缩略图入口使用同一文件名校验、真实图片和存储范围。V16 同时保护片头从零开始的片段和整部归类。可移植备份保留清单、起止、文字和日期，不把同文两条合一。
- server/domains/discovery.py:3338 的旧保存会抹掉另一窗新增的清单。改成按打开时清单与用户本次变更求差。评分及笔记有旧值时原子比较，不允许删改已变化的记录。media_experience.py:975 新笔记回执遗失允许本页重试，保留相同文字的独立两条。
- Neon 完成记录、剧照、窄屏侧栏和笔记冲突四组前端补丁，主线合并与复验。apps/web/src/components/PersonalMemory.tsx:76 区分明确片源和仅有章节的路径。作品只展示本人的操作。沿图探索仅依现有索引，未替换播放器、既有画像、推荐算法与默认布局。
- 实包 HTTP PASS 55 / FAIL 0 与恢复补测 PASS 19 / FAIL 0。另有干净源码独立打包与主路径复测。415 项回归，按用户决定单独排除弹幕基底。前后端可复建输入及实测截图另存，未发布。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 20:55:01)

> 影响前序版本：在窄屏上，详情「更多」会根据可用空间调整弹出方向和滚动范围，原菜单项、播放参数和 Tab 收放侧栏的习惯不变。键盘聚焦卡片操作时也能看见按钮。

**2026-12-14 20:55:01 · 连续交付 03R · 窄屏修订**

- 正式审查追问无悬停操作，改用 390×844 触屏模式后发现仅断言点击成功会漏掉菜单被裁的问题。补实际边界、收起复位与截图对照。320、360、390、412、768、1366 六种宽度均未跨边。键盘反向聚焦可操作。原 03 只读保留。详情主操作与菜单排列不改。
- 解压包 33/33 真实接口，旧版带入与五次重开再回退，实测说明页 10 张图。按原版本编号内部保留。正式跨端仍待全面验收。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 20:46:28)

> 影响前序版本：保留首页主视觉、推荐排序、原播放和收藏入口。打开挑片范围时本页横幅暂停轮换，收起后恢复原间隔。片库返回复用同页行高。同源网页退出登录会同步关闭其他标签的私人界面。追更中主动想看还未进入待审池的项目也能继续等待。

**2026-12-14 20:46:28 · 连续交付 03 · 发现与挑片**

- 首次发现、目标版到达、可见收藏获得中文字幕或更高分辨率，统一按人按作品记录变化，查看不消已读。未查完单列，今天按设备偏移计算。主动想看复用旧选择，不派发下载。
- 原卡片与更多菜单保留常用动作。临时候选只存当前标签和当前账号的作品编号，不写长期兴趣。主动看本地正片才读取四张，按文件、时点、个人权限再校验。Web 同源图片按账号复核，独立客户端可走认证后随数据传图。
- Neon 负责动态、今晚候选及正片取样三组前端实作。主线在冷启动、跨页、换号和换文件实测后处理窄屏挡时间、退出仍暴露其他标签和片库回退跳一排。主线接入实际服务及下列恢复验证。
- 401 项回归、后补取样与追更组合、主线冻结与版本门禁、隔离索引类型检查通过。实包 HTTP PASS 33 / FAIL 0，配套本机档案 32 张截图。弹幕基底按本人授权免单项，未将其记作实测。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 19:59:42)

> 影响前序版本：普通想看仍为一步。创作者与伴侣的同一线索合并，嗅探记录按账号隔离，交付与入库分开，特定版本需本人选定。STRM 默认只播，授权保存要先设置可写接收库再明确确认。播放中断给手动换源选项，预览、截帧和已播秒数按实际来源。托盘退出等连接时间有界。旧播放内核、原文件和首份成品不动。

**2026-12-14 19:59:42 · 连续交付 02 · 内容到达与本地保存**

- 原有订阅池、雷达、素材和来源链路原地接续。外部工具回执明确拒收才可重试，超时和中断保留未知；旧版嗅探归属能从线索对证的恢复给原账号。附两次迁移和同名工具重试隔离反例。
- 管理员逐条选来源和接收位置。挂载与明确允许导出的提供方按范围核准，独立暂存、校验字节与首尾解码、关联原作品，不将占位文件当成片源复制，过期地址不入配置。自管 HTTP 提供方默认关闭。云盘不作常规预读。
- 前端四组实作由 Neon 在隔离副本完成并经主线复核。修正未到达拖动目标时错误保存秒数、保存管理入口、片源标记和错误回执。首次再跑发现开发日志同版本两条标题，改为原有前批小节。Windows 在 Range 连接已无请求时仍可卡住，限定托盘关闭时网络排空，应用生命周期继续等待。
- 390 项回归和后补 Windows 退出用例、主线冻结与版本门禁、纯索引类型检查通过。真实包 HTTP PASS 22 / FAIL 0，两账号跨版备份及五次实播重启后回退，详见开发交接。按要求不单验弹幕。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 18:49:52)

> 影响前序版本：仅对本地硬盘占位目录新接入时显式确认的 STRM 开后台扫描。雷达的想看、忽略、恢复与相应待审项一致，订阅入库备注按账号对证，旧本机点赞无法证明归属时原封保留。续播按版本记，未知版本须自选。播放出错可手动换版，未知时长不再假定两小时。既有布局、播放参数、模型与自动派发默认值保留。

**2026-12-14 18:49:52 · 连续交付 01 · Windows 本机稳定版**

- 阶段快照独立于里程碑号。可携带程序、空白归档、SHA-256、恢复说明及截图按阶段分开。端口占用拒绝启动，退出后可将完整可信 data 拖到新程序，先在临时目录校验，拒绝联接、变化、不完整、未收口的备份和覆盖现有数据。
- 现场复现 Windows 子进程因阻塞标准输入导致依赖初始化卡住，换非阻塞退出通知。整包空闲后建号、首次扫描和可视页增补、切账号、重启、手动换版验证见[记录](docs/ai-context/acks/web-delivery.md)。先分批读本地目录，聚焦当前和邻近条目。挂载盘禁高频轮询，STRM 刷新只读短文本，保留断挂与身份。
- 迁移按真实源关联，补版本级进度、便携合并和快照回退。雷达按账号、订阅、来源保存中断游标，保留部分成功并提供重试。兼容旧数据，已忽略和延后不重复提醒。调整历史回归样本与已确认的云盘首包、库存、字幕变体和工具注册契约相符。未放宽断言。
- 360 项服务端回归、独立索引中的 Web 类型检查及主线冻结和版本门禁通过。弹幕按用户豁免未单独验收。Windows 整包 HTTP 25/25、恢复 3→0→3。NAS 真实媒体只读隔离观察为独立实验，非全端/外站验收。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 16:57)

> 影响前序版本：Web 新增启用自动扫描的本地文件夹时立即开始发现，片库先显示可用条目。临时提高当前播放、详情、可见和邻近条目的处理顺序。未启用模型时收起不可用的生成入口，保留已有成果。追更失败不推进成功时间，重复待审项不再算作新增。

**2026-12-14 16:57 · 新盘首次使用与追更恢复**

- 本地遍历改为逐项发现，首次扫描按库防重入并分批发布，保留部分断挂资料。Web 空库同步跟进、卡片原位补充、播放期间后台让行。无封面时管理员可辨认文件名、末级目录及时长或大小。
- 分任务模型状态与缓存小说分离。视觉无新任务时保留上一次真实进度。巡检和手动查新沿用一致失败及去重语义。
- 正式 Chrome 入口与 NAS 独立实例分开核验，详见[记录及边界](docs/ai-context/acks/first-run-baseline.md)。保留播放器、云盘扫描、既有布局、权限及正式配置。

> 影响前序版本：订阅池、追更雷达、演员进度、批量查缺及聚合搜索按账号可见的片源判定拥有。只有资料的作品不再自动结束追更。想看升级时同一版本须符合已知条件。离线不清空归属。待审筛选和计数包含雷达 pending，重复拉取不重发同一渠道已想看的项目，不重置延后。忽略与恢复仅影响当前账号。

**2026-12-14 15:42 · 追更库存核对**
- 入库只按本次作品触发对账，订阅池区分 owned、is_online、target_met、target_online。保留既有发现与排序阈值。订阅池与聚合搜索两项旧回归样本补上“无片源可搜、不可判为拥有”的反例，仍保留有片源后的原断言。详见 docs/ai-context/acks/subscription-inventory.md。
- 真实 HTTP 与 Chrome 隔离实验 PASS 19 / FAIL 0。同步核验自动入库、雷达、订阅池、分库权限、迁移和冻结检查。无真实外站与生产数据，无历史任务批量回放。Neon 复核待补。

> 影响前序版本：弹幕迁移与恢复保留不同版本及独立记录。带版本的查询、新增和手动归属按目标影片与可见片源校验，冲突或无效版本返回 400。无版本的历史记录单列保留，全片查询仍返回合集。未改播放内核。

**2026-12-14 15:30 · 双版本弹幕后端（用户确认基础能力放行，豁免剩余验收）**
- user.db v10 保存来源身份、旧版本标识和待确认状态。用同片与路径唯一匹配，兼容旧字段及 Web 毫秒时间，统一详情、汇总、版本读写与归属。备份恢复按记录身份合并。旧库路径及行标识需保持稳定。
- 已跑的专项隔离样本中断重试后 5 → 5，反复增量及备份恢复无膨胀。真实播放、多端、真库和独立复核未验。相关回归的字幕来源数、视觉索引回填两处失败均在原始 94d047d 复现，未改原断言。

**2026-12-14 14:35 · 原批次记录**

> 影响前序版本：① **彻底取消热门网黄 60 条硬上限与大模型凭空编造拓展**：基于真机实测确认纯大模型冷推荐易编造虚假人物，现废除 `creator_discover_extra` 60 条上限与冷编造流程，升级为独立无上限 `user.db:creator_discover_entries` 表（支持完整分页、趋势热度、来源溯源与永久隐藏墓碑），旧 `/api/v1/creators/discover/ai-expand` 优雅降级返回提示不再编造名单（大模型仅在接入真实外部榜单/帖子时可选做结构化简介与风格提炼）；② **防本地片库与站外热榜混淆的物理与视觉双重隔离**：从「片库 → 国产自拍/网黄」撤除嵌入式站外发现页签（恢复 100% 纯本地拥有片库，仅保留右上角外跳入口「去发现页逛站外热榜 ↗」），将「热门网黄榜」独立落位至「发现」页且默认只显示「站外热榜 · 未收录」，并以紫/琥珀色「站外热榜」与绿色「库内已收 N 部」严格区分；③ **新增自动真人预览图与外部实时热榜插件生态**：新增 `CreatorVisualsService`（后台 2 线程自动拉取并经 YuNet 人脸核验、dHash 去重与本地 WebP 缓存 + 容量清理，通过 `/api/v1/creators/discover/asset/{filename}` 零裂图直出）；`PluginManager` 新增 `register_creator_trend_provider` / `ingest_creator_trends` 宿主能力，Caretaker 新增 `creator_trends_refresh` 每 12 小时自动同步，并附开源示例插件 `plugins-examples/creator_trends_feed/`。

**2026-12-14 15:00 · 既有体验保护与双入口接手演练（仅研发记录）**
- 从 83c6336 保存四个分支并在独立裸仓验证还原。Codex 与 Gemini 4 Neon 完成双向 CLI 评审，统一产品取舍、验收场景、迁移对照与下一项。加强 Web 转封装参数、桌面播放默认值与绑定、包名及沙盒只读挂载检查，增加故意改坏样本。未修改业务行为、用户版本或播放器。
- 隔离旧版 Web 首屏六张，HTTP 冒烟 PASS 22 / FAIL 0。另复现双版本弹幕丢一条和仅建档误判入库，均未放行。旧快照复现两处工具数量和一处网盘读取断言失败。详见 docs/DESIGN_AMANE_PARITY.md。未动用户片库。

### Upgraded (热门网黄系统 v2：无上限热榜表、YuNet 真人预览图缓存、外部实时热榜插件槽位与防混淆独立交互)
- **后端热榜库、视觉缓存与插件槽位 (`server/db/schema.py`, `server/db/connection.py`, `server/domains/creator_visuals.py`, `server/domains/creators.py`, `server/plugins/manager.py`, `server/caretaker/service.py`, `server/context.py`, `server/app.py`, `server/api/v1/m3_router.py`, `plugins-examples/creator_trends_feed/`)**:
  - 新增 `creator_discover_entries` 表及 `user` 库自动迁移，支持任意规模分页、`scope=unowned|owned|all`、`source` 筛选、`/ingest`、`/refresh`、`/dismiss`、`/sources` 与 `/asset/{filename}`；
  - 新增 `CreatorVisualsService` 后台自动拉取并本地化 WebP 预览图（最多 2 线程、YuNet 人脸核验、1500 文件/250MB 容量上限自动清理）；
  - 新增开源示例插件 `creator_trends_feed`（支持自定义 JSON/RSS 社区热榜源与可选 LLM 真实文本提炼），附 `tests/test_perf_plot_creators_upgrade.py` 回归覆盖。
- **前端防混淆交互与真图杂志墙 (`apps/web/src/components/media/CreatorWallView.tsx`, `apps/web/src/pages/DiscoverPage.tsx`, `apps/web/src/components/media/CreatorDiscoverView.tsx`, `apps/web/src/api/averaV1.ts`)**:
  - 「片库 → 国产自拍/网黄」回归 100% 本地库；「发现 → 热门网黄榜」升级为 3 图真人预览拼贴杂志墙、默认聚焦「站外热榜 · 未收录」、支持点击展开完整视觉档案抽屉（大图灯箱/嗅探/追更/不感兴趣隐藏）及「同步榜单与预览图 / 接入实时热榜插件」入口。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 13:55)

> 影响前序版本：① **全站核心接口深度提速与表级写入自动失效缓存**：首页缓存从 `30s` 延长至 `180s` 且收藏/观看历史写入立即失效，首页货架每排收敛至 8 张瘦身卡片并去除重复拷贝；演员人设衣橱彻底移除前台同步 `650ms` OpenCV YuNet 阻塞（改由 `max_workers=2` 后台异步补齐 + `180s` 缓存），大幅压缩响应体积；片库浏览、演员列表、每日推荐、创作者墙、剧情桥段、批量补译与章节估算全线接入基于表级写入追踪的 TTL 缓存；前端首页延后加载非默认标签下的剧情桥段并延长 React Query 缓存窗口；② **首页推荐横幅重构为全幅电影级视觉舞台**：全屏无边框宽幅横幅（横图满屏且顶部 18% 锚定防砍头、竖图柔光底幕+画廊立卡），补齐编号/标志/眼缘理由/评分/年份/片长/片商/可点击主演头像芯片与「稍后再看」快捷按钮，并将「继续观看」无缝叠层整合于横幅下缘大气渐隐区；③ **剧情桥段精准同义词归并 + 形似意不同保护**：新增 `CANONICAL_PLOT_SYNONYMS`（22 组确凿同义词自动合流）、`PLOT_TAG_FALSE_FRIENDS`（17 组形似意不同防误合并保护，移除盲目子串合并）及非剧情纯动作噪词清理；④ **「发现热门网黄」推荐图鉴与口味匹配引擎**：扩充内置热门创作者至 58 位（含中文展示名、平台、热度分级、3–5 个风格标签、简介、代表作与搜词），新增 `GET /api/v1/creators/discover`、`/ai-expand`、`/sniff`、`/subscribe` 及「网黄与自拍」/「发现」页双入口。

### Upgraded & Optimized (全站性能提速、电影级首页推荐横幅、剧情桥段同义词精准治理与热门网黄推荐图鉴)
- **后端全站性能与缓存治理 (`server/cache.py`, `server/db/connection.py`, `server/compat/router.py`, `server/ai/search_and_curate.py`, `server/domains/query_builder.py`, `server/ai/vision.py`, `server/domains/discovery.py`, `server/ai/subtitles.py`, `server/scraper/translator.py`, `server/domains/creators.py`, `server/context.py`)**:
  - 统一 `TableVersionTracker` 与线程安全 TTL 缓存，数据写入自动推进表版本失效缓存；
  - `compat_home` 移除全表窗口排序改用分库索引查询、瘦身货架响应、为 Hero 注入主演头像芯片 `actor_details`；`build_actor_wardrobe` 前台零阻塞、后台 `2` 线程温和补齐。
- **剧情桥段精准同义词归并与防误合并 (`server/ai/subtitles.py`, `server/db/migrate_v3.py`)**:
  - 新增 `CANONICAL_PLOT_SYNONYMS`、`PLOT_TAG_FALSE_FRIENDS`、`are_plot_tags_false_friends()`、`consolidate_plot_tag_synonyms()`，在启动与搬家时幂等合流同义标签、降级非剧情纯动作词并严格隔离形似意不同标签。
- **热门网黄发现与口味推荐引擎 (`server/domains/cn_creators_seed.json`, `server/domains/creators.py`, `server/api/v1/m3_router.py`, `tests/test_perf_plot_creators_upgrade.py`)**:
  - 58 位精选创作者完整人设档案 + 基于用户收藏/评分/历史/剧情偏好的口味打分与推荐理由 + 支持未收录创作者直接嗅探、追更与 AI 按风格拓展。
- **前端电影级横幅与热门网黄图鉴 (`apps/web/src/pages/HomePage.tsx`, `apps/web/src/components/media/CreatorDiscoverView.tsx`, `apps/web/src/components/media/CreatorWallView.tsx`, `apps/web/src/pages/DiscoverPage.tsx`, `apps/web/src/api/averaV1.ts`, `apps/web/src/App.tsx`, `apps/web/src/types/amane.ts`)**:
  - 全幅沉浸影院 Hero + 下缘叠层「继续观看」；「发现热门网黄」图鉴卡片墙（按平台/风格/仅看未收录筛选、口味排序、AI 拓展、一键复制搜词/嗅探/追更）。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 11:44)

> 影响前序版本：「批量中文补译」面板与后台补译策略全面对齐「批量剧情拆解」：`GET /api/v1/translate/plan` 不再被 `limit` 截断为假总数，直接返回全库真实 `eligible_total / done_total / pending_total / pending_title / pending_plot / cache_entries / est_cny / policy`；新增 `GET/PUT /api/v1/translate/policy`（`手动补译 / 新片自动 / 后台补齐` + `仅夜间低价时段`），并与 `AutoIngestPipeline._run_stage4` 及自治管家 `metadata_enrich` 真实联动；同时放宽批量补译上限至 200 部修复前端选 100 部时 422 校验拦截。

### Upgraded (批量中文补译卡片全面对齐批量剧情拆解：真实全库待译数、覆盖进度、费用预估与后台自动补齐策略)
- **后端补译统计与策略 (`server/scraper/translator.py`, `server/api/v1/m2_router.py`, `server/caretaker/service.py`, `server/ingest/pipeline.py`, `tests/test_wave123_backend.py`)**:
  - 新增 `estimate_translate_backfill()`、`get_translate_policy()`、`save_translate_policy()` 及 `GET/PUT /api/v1/translate/policy`；
  - Caretaker 后台任务仅在 `warm_mode='backfill'` 时按 `offpeak_only` 规则自动成批补译，入库阶段 4 同步遵守补译策略，附回归单测。
- **前端批量补译面板 (`apps/web/src/api/averaV1.ts`, `apps/web/src/components/admin/BatchAiBackfillPanels.tsx`, `apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`)**:
  - 展示「已译 / 待译」真实全库计数、中文覆盖率条（细分待译标题/简介及词条缓存数）、批次费用预估及「手动补译 / 新片自动 / 后台补齐 + 仅夜间低价时段」开关。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 11:35)

> 影响前序版本：① **人设衣橱全面升级 YuNet 人脸锚定精裁**：`_detect_person_and_garment` 优先采用内置 YuNet 人脸定位生成带头顶留白与服装躯干的 2:3 人物框（`crop_ver=2` / `v=face2`），旧衣橱裁切缓存自动刷新；② **剧情桥段标签防爆炸治理**：彻底取代 `hit_count >= 2` 粗放晋升，新增泛标签/性行为组合词过滤 `is_noisy_plot_tag()`、随库量自适应晋升阈值与自动晋升上限 `30` 个，启动与搬家自动将此前暴增的数千噪词降级回候选，用户手动新增的 `custom` 标签与精选 `seed` 标签永久受保护；③ **分诊收件箱已忽略条目永久墓碑化**：`_record_triage` 与 `list_items` / `batch_action` / Caretaker 严格联动同番号/同路径永久忽略保护，已忽略条目不再反复回流；④ **剧照视觉理解全量覆盖网盘影片剧照**：`start_vision_backfill` 仅跳过真实位于网盘挂载盘的裸路径，全面补全网盘影片在本地缓存与公开在线剧照的视觉理解；⑤ **MDCx / Amane 级前后缀默认集 + 自动挖掘 + 广告宣传片过滤**：新增内置站名/水印前后缀默认规则、删除记忆墓碑、`POST /api/v1/scraper/affixes/auto-discover` 自动挖掘及扫描期自动跳过直播/赌博广告片；⑥ **旧版搬家全用户通用加固**：统一在搬家引擎内处理 `LEGACY-ID-*` 孤儿清理、剧情标签净化、网盘挂载自动防风控标记与历史剧照本地化路径重链；⑦ **热门网黄 / 推特大神 / 国产自拍自动嗅探与外置 AI Harness / 播放器跳转**：新增 43 条热门创作者种子字典、`POST /api/v1/creators/{id}/sniff` 别名扩展嗅探与去水印评分、`POST /api/v1/creators/{id}/subscribe` 订阅池追更；Web 端补齐「交给我的 AI 助手 ↗」外置 Harness 脱敏上下文交接（Antigravity / Cursor / VS Code / Claude / Codex / 自定义协议）并扩展外置播放器至 mpv / PotPlayer / IINA / VLC / Infuse。

### Upgraded & Fixed (八项综合体验与治理升级：衣橱人物精裁、网盘剧照理解、剧情标签防爆炸、已忽略墓碑、MDCx 前后缀自动挖掘、搬家通用加固、热门网黄自动嗅探与外置 Harness 交接)
- **后端视觉、剧情与搬家 (`server/ai/vision.py`, `server/ai/subtitles.py`, `server/db/migrate_v3.py`, `server/providers/legacy_amane.py`)**:
  - 接入内置 YuNet 人脸检测锚定衣橱 2:3 人物框并升级 `face2` 缓存版本；`start_vision_backfill` 改为逐张剧照检查 `_usable_stills()`，全面支持网盘影片的本地缓存及在线剧照；
  - 新增 `is_noisy_plot_tag()`、`adaptive_plot_promote_threshold()`、`prune_exploded_plot_tags()` 与 `custom` 状态保护，收敛数千暴增噪词；
  - `LegacyMigrationEngine` 新增孤儿 `LEGACY-ID-*` 清理、搬家后剧情标签净化、网盘路径自动标记 `is_cloud_mount` 及历史 `/resources/` 剧照重链。
- **后端分诊、清洗与创作者嗅探 (`server/scraper/engine.py`, `server/scraper/triage.py`, `server/caretaker/service.py`, `server/ingest/pipeline.py`, `server/db/canonical.py`, `server/scraper/affix_learner.py`, `server/providers/local_dir.py`, `server/domains/cn_creators_seed.json`, `server/domains/creators.py`, `server/domains/creator_enrichment.py`, `server/ingest/sniffer.py`, `server/api/v1/m2_router.py`, `server/api/v1/m3_router.py`, `server/api/v1/creators_router.py`)**:
  - `_record_triage` 与 `TriageInboxService` 串行校验同路径/同番号 `ignored`/`non_standard` 永久墓碑；
  - `AffixLearner` 内置 MDCx/Amane 默认前后缀集、支持 `prefix|suffix|contains`、删除墓碑与 `auto_discover_affixes()` 自动挖掘；`local_dir.py` 自动过滤直播/赌博宣传片；
  - 新增 `cn_creators_seed.json` 热门网黄/推特/国产创作者种子字典及 `sniff_creator_resources()` 别名扩展嗅探与订阅接口，附 `tests/test_wave123_backend.py` 完整回归覆盖。
- **前端外置交接与交互升级 (`apps/web/src/adapters/harness.ts`, `apps/web/src/adapters/player.ts`, `apps/web/src/components/overlays/GlobalOverlays.tsx`, `apps/web/src/components/admin/MigrationAndCaretakerPanels.tsx`, `apps/web/src/pages/AdminConsolePage.tsx`, `apps/web/src/components/admin/BatchAiBackfillPanels.tsx`, `apps/web/src/components/admin/ScraperCenterPanel.tsx`, `apps/web/src/components/media/CreatorWallView.tsx`, `apps/web/src/pages/DetailPage.tsx`, `apps/web/src/components/layout/AppShell.tsx`, `apps/web/src/api/averaV1.ts`, `apps/web/src/types/amane.ts`)**:
  - 搜索框底部与诊断交接弹窗新增「交给我的 AI 助手 ↗」外置 Harness 切换与脱敏交接；详情页与设置新增 VLC / Infuse 外置播放器；
  - 刮削清洗规则支持前缀/后缀/包含分类、内置/自动标识与一键「自动挖掘新前后缀」；创作者页新增「嗅探资源」弹窗与「追更新作」开关。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 10:50)

> 影响前序版本：彻底堵死入库阶段 2/3 与字幕清单中所有可能触碰网盘挂载目录的路径：`list_item_subtitles()` 新增 `include_cloud` 开关并在阶段 3 固定传入 `include_cloud=False`，同时将 `list_item_subtitles`、`extract_embedded_soft_sub`、`load_cues_with_source`、`_try_write_local_sidecar` 的磁盘探测全部收入 `try/except OSError` 与网盘路径隔离；入库重排与启动执行时自动清空旧错误文案。

### Fixed (堵死入库阶段 2/3 与字幕清单残余网盘 FUSE 探测漏网点)
- **字幕服务与入库管线 (`server/ai/subtitles.py`, `server/ingest/pipeline.py`, `tests/test_wave123_backend.py`)**:
  - `list_item_subtitles()` 支持 `include_cloud` 参数并对 `p.is_file()`/`p.stat()` 捕获 `OSError`；`_run_stage2` 与 `_run_stage3` 统一固定 `include_cloud=False`；
  - `extract_embedded_soft_sub`、`load_cues_with_source`、`_try_write_local_sidecar` 补充 `is_path_on_cloud_mount` 与 `OSError` 保护；`enqueue_from_scan` 与 `process_job` 启动时清空 `last_error`；
  - 新增 `test_list_item_subtitles_and_stage3_never_touch_cloud_fuse` 回归单测。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 10:25)

> 影响前序版本：① **已有元数据影片新增文件不再重复触发外网刮削**：`IngestPipeline._run_stage1` 新增 `_has_existing_metadata()` 检测，对已有标题+海报+演员/简介/标签/日期的影片自动复用既有档案（`reused_existing_meta: true`），只绑定新文件与更新版本/订阅池，零外网刮削；② **入库流水失败任务支持一键批量重试与同类批量重试 + 明确行内反馈**：新增 `POST /api/v1/ingest/pipeline/retry` 与 `GET /api/v1/ingest/pipeline/status?state=failed`，前端每条记录支持独立加载态与行内结果提示，并提供「仅看失败」「一键重试全部失败」「重试同类 (N)」与 2 秒自动进度刷新。

### Upgraded (入库流水行内反馈、同类失败批量重试 & 已有元数据自动复用不重复刮削)
- **后端入库管线 (`server/ingest/pipeline.py`, `server/api/v1/m3_router.py`, `tests/test_wave123_backend.py`)**:
  - 新增 `_has_existing_metadata()` 跳过已有完整元数据影片的外网刮削，阶段 3 同时跳过已拆解章节影片的在线字幕搜索；
  - 新增 `_error_group_key()`、`retry_jobs()` 与 `POST /api/v1/ingest/pipeline/retry` 接口支持单条、同类错误与全部失败批量重排，附回归单测。
- **前端入库流水面板 (`apps/web/src/api/averaV1.ts`, `apps/web/src/components/admin/ScraperCenterPanel.tsx`)**:
  - 新增「全部 / 仅看失败」筛选、「一键重试全部失败」「重试同类 (N)」、单行「重试 / 重刮」即时旋转状态与行内结果提示条，排队处理时每 2 秒自动刷新状态。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 10:15)

> 影响前序版本：修复本地影片因同番号网盘备份目录短暂断开（`Errno 107 / ENOTCONN`）而被连带判定「处理失败」的 Bug：`IngestPipeline._run_stage3` 后台字幕扫描严格固定 `include_cloud=False` 不触碰网盘目录，`SubtitlePlotService.discover_subtitles` 将 `vp.parent.is_dir()` 纳入 `try/except OSError` 并补充路径级网盘判定，同时将底层 FUSE 断连错误翻译为可行动中文提示。

### Fixed (修复本地影片入库被网盘 FUSE 短暂断连 `Errno 107` 牵连报错)
- **字幕发现与入库容错 (`server/ai/subtitles.py`, `server/ingest/pipeline.py`, `tests/test_wave123_backend.py`)**:
  - `discover_subtitles()` 同时按 `library_key` 与 `is_path_on_cloud_mount()` 隔离网盘源，并将 `vp.parent.is_dir()` 收入 `try/except OSError`；
  - `_run_stage3()` 不再对本地多源影片传入 `include_cloud=True`；新增 `_humanize_error()` 把 `ENOTCONN/ESTALE/EIO/EACCES` 转为清晰中文提示。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-14 00:49)

> 影响前序版本：**紧急修复并发 FFmpeg 风暴导致 NAS 满载卡死的严重问题**：新增全服 FFmpeg 并发与线程总闸（`server/media/ffmpeg_guard.py`）——全服重编码（动态封面/动态肖像/GIF/预览雪碧图）严格限并发为 1（`-threads 2` + `nice +10`）、轻量截帧（章节帧/剧照探测/字幕提取/vHash）限并发为 2（`-threads 1` + `nice +10` + 0.35s 繁忙快速降级回剧照/海报），OpenCV 线程上限锁为 1，后台预热启动延后至 60s、每轮限 6 封面 + 3 肖像且间隔 3s 冷却。

### Fixed (修复几十个 FFmpeg 并发跑满 NAS CPU 与磁盘的严重 Bug)
- **全服 FFmpeg 并发与线程总闸 (`server/media/ffmpeg_guard.py`, `server/media/live_portrait.py`, `server/compat/m35_compat.py`, `server/domains/discovery.py`, `server/domains/media_experience.py`, `server/media/streaming.py`, `server/media/vhash.py`, `server/media/fingerprint.py`, `server/ai/subtitles.py`)**:
  - 统一所有 `ffmpeg` 调用走 `run_ffmpeg_guarded()`，彻底杜绝剧情桥段多场景同时加载、悬停动图与后台预热叠加导致的几十路无限制全核并发；
  - `tests/test_wave123_backend.py` 新增 `test_ffmpeg_global_concurrency_and_thread_guard` 回归门禁。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 23:59)

> 影响前序版本：① **标签/分类全量分页加载**：`GET /api/v1/facets/top` 新增 `offset`/`total`/`has_more`（上限提至 200），全站标签页、媒体库筛选与高级筛选全部升级为无限滚动+「加载更多」直达最后一条；② **剧情桥段全面修复与零 AI 全库回填演进**：`list_plot_tags_summary` / `list_plot_tag_scenes` 彻底剔除 `LEGACY-ID-*` 幽灵残留、为全部剧情标签解析封面（移除 60 条上限）、统一返回 `tag / scenes / items` 完整封面契约，并复刻自动升格 + 零 LLM Token 万级全库回填（`backfill_plot_tags_zero_ai` / `add_custom_plot_tag`）；③ **管理台批量 AI 控制台全面升级**：修复 `/api/user/chapters/backfill/*` 与 `/api/user/vision/engine/*` 缺失路由，为批量剧情拆解/中文补译/剧照理解提供批次选择、费用预估、触发策略、闲时开关、实时进度条、暂停与滚动日志，并内嵌「剧情标签演进与免 AI 刷新」条；④ **演员动态肖像周期轮换**：后台预热每 7 天自动低优先轮换本地动态肖像片段保持新鲜感；⑤ **追更雷达口径统一与磁力嗅探升级**：演员详情页与追更雷达页共享唯一真相源 `compute_actor_radar_progress()`（剔除合集/忽略/墓碑并规范番号），`ResourceSnifferService` 新增 JavDB `#magnets-content` 与 JavBus AJAX 磁力提取并统一返回 `links / items / top_resources`（含体积与标签徽章），前端预览弹窗自动回显已缓存链接；⑥ **人设衣橱精准度与剧照展示重构**：收紧视觉服装关键词剔除纯剧情词，每套造型每部影片严格只保留最贴合的 1 张穿衣剧照（优先剧照胜过海报），保证卡片件数与展开数 100% 一致；⑦ **演员详情页通用插件挂载点**：前端支持展示任意声明 `mount: "actor_detail"` 的插件批量选择与执行弹窗（个人私有插件独立安装于用户外部 `/plugins/` 目录，绝不合入公开主仓）。

### Upgraded & Fixed (十项全链路体验精磨：标签全量加载、剧情演进与零 AI 回填、批量 AI 控制台、人设衣橱剧照精准化、雷达对齐与磁力升级、肖像轮换、演员详情通用插件挂载)
- **标签分页与剧情桥段修复 (`server/domains/query_builder.py`, `server/api/v1/m35_router.py`, `server/ai/subtitles.py`, `server/compat/m35_compat.py`, `apps/web/src/pages/FacetsPage.tsx`, `LibraryPage.tsx`, `AdvancedFilterPage.tsx`)**:
  - 支持 `offset` 分页与 `has_more` 全量加载；`list_plot_tags_summary` 与 `list_plot_tag_scenes` 与真实 `catalog_items` 取交集彻底消除 `LEGACY-ID-*` 幽灵并全量补齐封面；新增 `backfill_plot_tags_zero_ai()` 与 `add_custom_plot_tag()` 实现零模型消耗毫秒级回填。
- **人设衣橱精准化 (`server/ai/vision.py`, `apps/web/src/pages/ActorDetailPage.tsx`)**:
  - 剔除相部屋/出差/纯爱/SM 等非造型剧情词；优先检测 `extrafanart_json[:6]` 穿衣剧照并严格按 `(造型, 影片)` 去重保留 1 张最佳剧照，确保 `film_count === count === len(stills)`；展开弹窗直出匹配剧照并支持大图预览与跳转详情。
- **雷达口径统一、磁力升级与动态肖像轮换 (`server/ai/search_and_curate.py`, `server/domains/discovery.py`, `server/ingest/sniffer.py`, `apps/web/src/pages/RadarPage.tsx`)**:
  - 抽出 `compute_actor_radar_progress()` 作为演员详情与雷达页共同数据源；`sniffer.py` 新增 JavDB 详情 `#magnets-content` 与 JavBus `/ajax/uncledatoolsbyajax.php` 磁力解析并对齐 `links`/`items` 契约；`discovery.py` 新增 `rotate_stale_live_portraits()` 每 7 天轮换本地演员动态肖像。
- **批量 AI 控制台与演员页通用插件挂载 (`server/scraper/translator.py`, `server/ai/vision.py`, `server/api/v1/m2_router.py`, `apps/web/src/components/admin/BatchAiBackfillPanels.tsx`, `apps/web/src/components/plugins/ActorPluginBatchModal.tsx`)**:
  - 补齐后台异步补译与兼容接口，升级管理台三张批量 AI 任务卡；在演员详情页支持任意外部插件挂载 `actor_detail` 批量勾选执行弹窗；`tests/test_wave123_backend.py` 新增全覆盖回归单测（39/39 通过）。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 22:57)

> 影响前序版本：**修复高危存储清理误判 Bug**：此前 `SearchStatsTierService._referenced_resource_keys()` 仅统计 `catalog_items.poster_path/fanart_path`，遗漏了迁入的 `catalog_items.extrafanart_json`（143,540 张本地剧照 ≈ 5.52 GB）与 `actors.avatar_path`（2,159 张演员头像 ≈ 70 MB），导致这 5.6 GB 正在使用中的图片被误标为可清理缓存；现已将剧照、演员头像、写真与喜欢剧照全部纳入受保护引用白名单，仅真正无人引用的残留旧图（约 15.6 MB / 265 张）允许清理。

### Fixed (修复存储清理误把在用剧照与演员头像归类为可清理孤图的严重漏洞)
- **存储引用保护 (`server/domains/search_stats_tier.py`, `tests/test_wave123_backend.py`)**:
  - `_referenced_resource_keys()` 补齐扫描 `catalog_items.extrafanart_json`、`actors.avatar_path`、`actor_gallery.url` 与 `still_likes.url`，并兼容任意 `/resources/` 子路径；
  - 将受保护卡更名为「迁入海报、剧照与演员头像（受保护）」，可清理卡收口为「残留无效旧图」，附防回归单测。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 22:50)

> 影响前序版本：全面清理管理台「系统」「插件」及个人投屏口令页面中残留的工程术语（`docker.sock`、`SQLite`、`catalog.db`/`user.db`、`WebP 派生缓存`、`4MB 对齐落盘块`、`在线热备`、`11 类资产`、`非破坏回滚`、`Streamable HTTP`、`Docker bridge`、`WAN`、`viewer`/`admin` 英文后缀、`异名演员无损归并`、`故障隔离`、`吊销`等），统一收口为简洁自然的面向用户中文文案，严格对齐任天堂式极简与零技术黑话规范。

### Refined (管理台「系统 / 插件」与存储清单全量去工程黑话)
- **后端存储块文案 (`server/domains/search_stats_tier.py`)**: 重写 `storage_report()` 11 项存储/缓存卡片的 `label / desc / origin / clean_consequence`，移除数据库文件名、技术编码词与内部缓存实现细节。
- **前端管理与设置界面 (`apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`, `UsersAndSessionsPanel.tsx`, `ScraperQualityOrganizerPanels.tsx`, `MigrationAndCaretakerPanels.tsx`, `apps/web/src/pages/AdminConsolePage.tsx`, `MinePage.tsx`)**: 全面替换为日常中文表达。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 22:36)

> 影响前序版本：① **插件卡片动作按钮与配置项修复 + 管理台独立「插件」页签**：修复 `PluginManager.list_plugins()` 未将 `id / actions / config_schema / description` 扁平化暴露导致前端插件卡片完全不显示动作按钮和配置表单的 Bug，将插件生态升级为管理工作台独立「插件」页签，并新增动作执行结果内联展示与候选勾选入池交互；② **MCP 私有插件共创全闭环**：新增管理台一键开关「允许外部 AI 通过 MCP 编写私有插件」（`GET/PUT /api/v1/mcp/settings`）及 `list_plugins` / `configure_plugin`（严禁敏感密码字段经对话传递）/ `invoke_plugin_action` 三个 MCP 工具，并更新 `get_plugin_sdk_spec` 与沙盒宿主 API；③ **全局修复 HTTP 局域网剪贴板复制失效**：新增 `copyToClipboard()`（安全上下文走 `navigator.clipboard`，HTTP 局域网自动降级 `<textarea> + execCommand('copy')`），覆盖令牌复制、脱敏诊断包、文件路径、投屏直链与磁力链接；④ **悬停防砍头动图替代旧 16:9 章节擦洗 + 播放器截动图四合一闭环**（严禁影片详情页主演头像动画）：`PosterCard` 悬停告别易砍头的 16:9 雪碧图裁切，改为展示按人脸/上部权重裁切的 3:4 防砍头无声动图（后台自动预热热门/最新本地影片 + 悬停按需生成 + 严格网盘隔离 + LRU 容量上限）；首页 Hero Banner 支持宽银幕「动态/静态」画幅切换；播放器新增「截动图」四合一浮层（下载 720p GIF / 设为本片动态封面 / 设为演员动态肖像 / 存入高光片段墙）；高光片段墙与详情高光页平时静态、悬停播放 2.5s 无声动图。

### Upgraded & Fixed (插件动作与 MCP 共创闭环 + HTTP 剪贴板修复 + 防砍头悬停动图自动预热 + 截动图四合一)
- **插件列表契约与 MCP 私有插件共创 (`server/plugins/manager.py`, `server/mcp/server.py`, `server/mcp/router.py`, `server/api/v1/m3_router.py`)**:
  - `list_plugins()` 顶层输出 `id / actions / description / author / schedules` 并兼容标准 JSON Schema 与扁平字段字典两种 `config_schema`；沙盒测试补充 `get_config / fetch_rss_items / query_catalog_status / register_content_type`；
  - `is_mcp_plugin_write_enabled()` 支持环境变量或 `user.db app_settings` 管理台开关双通道；新增 `list_plugins`、`configure_plugin`（拒绝 `password`/敏感字段明文）、`invoke_plugin_action` MCP 工具。
- **防砍头动态封面自动预热与四合一动图接口 (`server/media/live_portrait.py`, `server/domains/media_experience.py`, `server/domains/discovery.py`, `server/domains/query_builder.py`, `server/compat/router.py`, `server/compat/m35_compat.py`)**:
  - 新增 `generate_item_live_cover`（3:4 人脸居中防砍头 + 16:9 宽银幕双规格）、`generate_actor_live_portrait_at`、`generate_live_highlight_clip` 与 `prewarm_local_live_covers`（接入后台闲时预热守护线程，严格执行 `cloud_guard` 与 LRU 上限）；
  - 新增 `/api/user/items/{id}/live-cover*`、`/api/user/highlights/live/{fid}/{ms}.webp`、`/api/user/clips/{id}/export-gif`、`/api/user/clips/gif/{filename}` 与 `/api/user/clips/{id}/apply`。
- **Web 端插件页签、剪贴板工具与动图闭环 (`apps/web/src/utils/clipboard.ts`, `apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`, `apps/web/src/pages/AdminConsolePage.tsx`, `apps/web/src/components/media/PosterCard.tsx`, `apps/web/src/pages/HomePage.tsx`, `apps/web/src/pages/PlayerPage.tsx`, `apps/web/src/pages/DetailPage.tsx`, `apps/web/src/pages/DiscoverPage.tsx`, `apps/web/src/pages/RadarPage.tsx`)**:
  - 全站切换 `copyToClipboard()`；管理台独立「插件」页签；`PosterCard` 切换为防砍头悬停动图；`HomePage` 英雄横幅支持动态/静态切换；`PlayerPage` 新增「截动图」四合一浮层；高光页支持悬停播放动图；详情页主演头像保持静态。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 22:12)

> 影响前序版本：① **彻底修复网盘挂载视频起播慢/半天加载不出**：重构 `CloudBlockCache.iter_range()` 为「首块 64 KiB 立即吐出 + 单文件句柄连续流式直传 + 头部/尾部被动落盘缓存」，消灭原本每次读满 4 MiB 才吐首字节且每 4 MiB 关闭重开 FUSE 句柄导致的 16s 级冷启动阻塞；同时修复播放器首帧双流碰撞（等片源签发完成再挂流）并新增缓冲提示与一键切换 Remux/外部播放器容错；② **首页 Hero Banner 升级全幅宽银幕视觉舞台**：高度提升至 `440–480px`，横图改为右侧 82% 满幅铺开（焦点锚定上部 20% 不砍头、零黑边浪费），竖图改为满幅氛围底+高定 2:3 独立主视觉大海报；③ **插件宿主能力扩展（保持主仓 100% 通用 MIT 纯净）**：向插件宿主 API 新增通用的 `fetch_rss_items()`、`query_catalog_status()` 与实时 `get_config()`，支撑用户在外部 `/plugins` 卷中独立挂载个人私有订阅源与选片工作流插件（绝不进入公开主仓或作为默认插件）。

### Upgraded & Fixed (网盘起播极速化 + 首页全幅宽银幕 Banner + 通用 RSS/片库插件宿主能力)
- **网盘播放流式加速与播放器容错 (`server/media/streaming.py`, `apps/web/src/pages/PlayerPage.tsx`)**:
  - `direct_play_response()` 复用 `probe_path` 的 `stat` 消除 FUSE 二次 `stat()`；`CloudBlockCache.iter_range()` 改为首块 64 KiB 即时直吐、单句柄连续 256 KiB 流式传输与头尾块被动落盘；
  - `PlayerPage.tsx` 增加 `streamReady` 门控避免 `<video>` 挂载瞬间先发旧 compat 流再被 v1 签发流打断碰撞，补充缓冲加载态与 HEVC/流波动一键切换 Remux/外部播放器浮层。
- **首页全幅宽银幕 Banner (`apps/web/src/pages/HomePage.tsx`)**:
  - 升级为 `min-h-[380px] md:h-[440px] lg:h-[480px]` 全幅宽银幕，横图右侧 82% `object-cover object-[50%_20%]` 无黑边铺满，竖图配柔光宽幅背景 + 高定大海报。
- **通用插件宿主能力 (`server/plugins/manager.py`, `tests/test_wave123_backend.py`)**:
  - 新增通用 `host.fetch_rss_items()`、`host.query_catalog_status()` 与 `host.get_config()`，附完整单测。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 21:46)

> 影响前序版本：下线「发现 → 按线索精准挖宝」中与媒体库高级筛选高度重复且交互冗余的 **「按标签找系列」** 卡片与子视图，Chapter 03 改为干净的双列布局（保留「番号前缀字典」与「自建虚拟分类」），同时减少发现页一次多余的热门标签请求。

### Removed & Refined (精简发现页冗余入口：移除「按标签找系列」)
- **发现页收敛 (`apps/web/src/pages/DiscoverPage.tsx`)**:
  - 移除 `series_by_tag` 视图、`SeriesByTagsPanel` 挂载与 Chapter 03「按标签找系列」视觉卡片，移除不再使用的 `discover-hub-top-tags` 请求；将 Chapter 03 调整为 `md:grid-cols-2` 平衡双列。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 21:42)

> 影响前序版本：**大幅修复「人设衣橱」严重漏召回、男优连坐误删与重复写真卡问题**：① 演员人数上限改为仅统计女演员（且带「单体作品 / 単体作品」标签永不因配戏男优多而被误杀）；② 补齐真实高频中文/日文造型标签（「高中女生」「恋腿癖」「白天出轨」「礼仪小姐」「姐姐/御姐/痴女」「拘束/捆绑/SM」等），同时纳入 `original_title`、系列名与简介前段做交叉识别；③ 视觉分析改为负责封面/剧照排序优选（高置信度主造型 + 穿衣完整度优先）而非把已标中标签的整部影片一刀切踢出衣橱，并保证每个造型的剧照列表按「每部作品优先取 1 张最佳图」展开，确保点进「对应作品」与卡片部数完全一致；④ 移除与上方「写真」区完全重复的 `精修写真` 伪造型卡。

### Fixed (人设衣橱高召回重构 + 仅限女演员计人数 + 封面主造型优先排序)
- **人设衣橱引擎 (`server/ai/vision.py`, `tests/test_wave123_backend.py`)**:
  - `build_actor_wardrobe()` SQL 改为统计 `female_cast_count` 并对「单体作品 / 単体作品」豁免群演剔除，查询上限扩至 360 部按发行日期倒序；
  - `WARDROBE_PROFILES` 扩充高频中/日文标签并新增「诱惑御姐」、将「紧身战衣」升级为「紧身束缚」分离拘束皮衣与女教师封面；`_film_outfit_cues()` 扩展解析 `original_title`、`series`、`plot`；
  - 废除未分析封面 `v >= 3.0` 硬杀与分析失败无兜底丢片缺陷，改为影片级封面兜底召回 + 主造型独占度/低肤色比封面打分 + 按作品去重首图排序；移除 `source == "gallery"` 的重复 `精修写真` 货架。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 21:30)

> 影响前序版本：① **演员头像与写真全面净化（恢复官方头像优先 + YuNet/SFace 真人本尊核验）**：修复演员列表与详情页此前被随机抓回来的网络杂图（纯色文字卡、3D 巴士、INS 截图、DVD 封套）反客为主覆盖官方高清头像的缺陷，现在静态头像严格优先采用官方/gfriends 肖像；将 OpenCV 5.1 下静默失效的旧 Haar 级联替换为内置 **YuNet 神经人脸检测 + 社交媒体截图/纯色文字卡拦截 + 可选 SFace（Apache-2.0）本尊人脸特征比对**，并新增历史写真巡检清洗接口 `POST /api/user/actors/gallery/audit`（永久拉黑误抓杂图，绝不误删用户上传与 gfriends 官方图）；② **节制复用的「动态肖像 (Living Portrait)」**：支持复用写真墙中经核验的多帧动图（如相泽南/泷本雫叶/蜜美杏/村上悠华），并新增基于**严格本地非网盘独演影片**的 YuNet+SFace 正脸追踪裁剪 2.4 秒 12fps 3:4 无声动态 WebP 引擎（独立 400 张 / 200 MB LRU 容量上限，零网盘风控）；演员列表默认保持安静统一静态肖像，仅带极简 `LIVE` 微标、鼠标悬停单卡才渐隐预览，详情页顶部单焦点播放并提供 `动态/静态` 切换、悬停「换一帧」与按需一键生成。

### Added & Fixed (演员头像优先级修复 + YuNet/SFace 非人非本人写真净化 + 节制版动态肖像)
- **肖像质量与本尊核验 (`server/media/portrait_verify.py`, `server/domains/discovery.py`)**:
  - 新增 `inspect_portrait_bytes()`（YuNet 多帧/单帧人脸检测 + 顶部/底部白条 UI 截图检测 + 量化色块纯色图文卡拦截）与 `verify_actor_identity()`（基于 `cv2.FaceRecognizerSF` + 按需缓存至 `assets/models/face_recognition_sface_2021dec.onnx`，仅以官方/gfriends 肖像做基准特征，离线优雅降级）；
  - 修正 `list_actors()` / `get_actor_detail()` 静态头像优先级（官方 `avatar_path` → `gfriends` → 静态写真兜底），新增 `audit_actor_galleries()` 清理既有网络杂图并标记 `bad=1`。
- **节制版动态肖像引擎与前后端交互 (`server/media/live_portrait.py`, `server/compat/m35_compat.py`, `apps/web/src/pages/ActorsPage.tsx`, `apps/web/src/pages/ActorDetailPage.tsx`, `apps/web/src/api/client.ts`, `apps/web/src/types/amane.ts`, `tests/test_wave123_backend.py`)**:
  - 新增 `generate_actor_live_portrait()`（严格校验非网盘本地在线文件、独演优先、早段人脸清晰度与身份打分、3:4 人眼 32% 构图裁切、`libwebp_anim` 2.4 秒无声循环、400 文件 / 200 MB LRU 清理）及 `GET/POST/DELETE /api/user/actors/{aid}/live-portrait`；
  - 后台预热节制限定在「收藏 / ≥4 星 / Top 24 女演员」（每轮最多补 8 位）；前端实现列表静默悬停单卡唤醒与详情页单焦点 `动态/静态` 开关、「换一帧」与一键「动态肖像」。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 21:11)

> 影响前序版本：① **彻底修复「未识别/刮削失败的 JAV 影片被自动归入小视频」缺陷**：`classify_media_item` 对带站点广告前缀或长片未识别条目（`ambiguous_dirty_name`）不再落入 `clip`，而是保留在 `jav` 大类并进入刮削收件箱；`infer_dir_default_content_type` 补齐 `JAV / GIGA / 破解 / 无码流出 / 有码 / 无码` 目录自动识别（优先级低于 `欧美 / 里番 / FC2 / 国产`，避免跨类误判），真正短视频/竖屏片段不再误入待核对收件箱；② **增强无分隔符站点广告前缀解析**：`canonical.py` 现可剥离紧贴番号的站点前缀（如 `www.98T.laSNOS-161_LTX.mp4` → `SNOS-161`、`www.98T.laIPX-954...` → `IPX-954`、`hhd800.comFC2-PPV-1234567.mp4` → `FC2-PPV-1234567`）；③ **历史修复扩展**：`reconcile_resolved_triage()` 在清理已解决收件箱错挂片源的基础上，新增两步幂等自愈——自动把可重新解析的旧 `FP-*`/`NONSTD-*`/`NS-*` 副本并入已有正式番号档案并清掉空壳，同时将非小视频目录或 `ambiguous_dirty_name` 误归为 `clip` 的未锁定条目恢复回正确大类。

### Fixed (杜绝未识别/刮削失败 JAV 落入小视频 + 无分隔符站点前缀解析 + 历史误分类一键自愈)
- **分类器与自动入库分流 (`server/media/classifier.py`, `server/ingest/pipeline.py`)**:
  - `infer_dir_default_content_type()` 新增 JAV 目录关键词识别；`classify_media_item()` 在 `looks_dirty_jav` 路径返回 `content_type="jav"`、`meta_exp=True` 而非 `"clip"`；
  - `pipeline.py` 将 `is_non_jav_direct` 调整为 `content_type not in ("jav", "fc2") and t0_status != "triage"`，使正常 `clip` 直通入库不进收件箱，脏命名 JAV 稳留 `jav` 并进收件箱。
- **连体广告前缀解析与历史对账 (`server/db/canonical.py`, `server/scraper/triage.py`, `tests/test_wave123_backend.py`)**:
  - 新增 `_GLUED_AD_PREFIX_RE` 剥离无分隔符紧贴番号的下载站域名；
  - `TriageInboxService.reconcile_resolved_triage()` 扩展 Pass 2（重新解析 `FP-*`/`NONSTD-*`/`NS-*` 并安全并入已有正式影片、清理孤立空壳）与 Pass 3（恢复误归 `clip` 的未锁定条目并返回 `reclassified_clips` 计数），新增回归单测全绿。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 20:54)

> 影响前序版本：① **字幕搜索与 JavZimu 验证码修复**：迅雷字幕接入多变体补搜（`MIDE-001` 无果自动补查 `MIDE001` / FC2 简码等并去重）且兼容带签名参数的下载链接；彻底修复影片详情页字幕弹窗把 base64 验证码图当纯 `<svg` 渲染导致只显示小白条且提交漏传 `captchaId` 的缺陷，弹窗遇需验证自动拉图并支持点击换图；② **中文优先刮削与自动翻译**：合并多源元数据时真中文标题/简介优先于日文假名，落库刮削自动优先查翻译缓存 → LLM 精译 → 免费公网翻译兜底（保留 `original_title`），并在影片详情页「剧情梗概」旁新增一键「译为中文」；③ **AI 今日用量与可编辑限额面板**：修复「AI 模型」页读错用量字段导致一直显示 `0 tok` 的问题，新增实时三项额度进度条（每日后台处理部数 / 后台 Token / 交互 Token + 分功能统计 + 熔断复位）与内联「调整限额」表单（部数、Token 与运行时段随时可改）。

### Upgraded & Fixed (迅雷字幕多变体补搜 & JavZimu 验证码修复 + 中文优先刮削与单片翻译 + AI 今日用量与限额面板)
- **字幕搜索与验证码闭环 (`server/ai/subtitle_providers.py`, `server/compat/m35_compat.py`, `apps/web/src/pages/DetailPage.tsx`)**:
  - `XunleiSubtitleProvider.search()` 新增无横杠/小写/FC2 简码变体自动补搜与 URL 去重，剥离查询串提取字幕后缀；修正 `avsubtitles.com` 过时引导文案；
  - `DetailPage.tsx` `ItemSubtitleModal` 完整支持 `data:image/*` / `http*` 验证码图片渲染与 `captchaId` + `answer` 提交（失败自动刷新新图），`m35_compat.py` 兼容 `answer` / `code` 字段与 `_last_captcha_id` 兜底。
- **中文优先合并、自动翻译与单片一键翻译 (`server/scraper/normalizer.py`, `server/scraper/translator.py`, `server/scraper/engine.py`, `server/context.py`, `server/api/v1/m2_router.py`, `apps/web/src/api/averaV1.ts`, `apps/web/src/pages/DetailPage.tsx`)**:
  - `normalizer.py` 对 `title` / `plot` 优先选用真中文候选；`translator.py` 接入免费 GTX 日译中兜底（写入 `translation_cache`）与 `translate_item_now()`；`engine.py` 落库刮削自动补译残留日文标题/简介并保留 `original_title`；新增 `POST /api/v1/items/{item_id}/translate` 与详情页「译为中文」按钮。
- **AI 今日用量看板与限额配置 (`server/ai/llm_core.py`, `apps/web/src/pages/AdminConsolePage.tsx`, `apps/web/src/api/averaV1.ts`, `tests/test_wave123_backend.py`)**:
  - `LLMCore.today_usage()` 补充 `item_limit` 与 `tokens` / `cost` 别名；`AdminConsolePage.tsx` 修复读错字段导致的 `0 tok` 假象，新增「今日用量」三项进度条（后台部数 / 后台 Token / 交互 Token）、分任务统计、熔断复位与一键展开的「调整限额」预设/自定义表单。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 20:40)

> 影响前序版本：① **彻底修复「纠偏重刮成功后元数据未刷新、旧错号空壳残留」缺陷**：收件箱单条纠偏、批量重刮、整组重刮与详情页重刮在命中正确番号后，现自动把原视频文件从旧错号空壳（如 `SONE-2001 / HMN-7880 / GVH-8520 / NONSTD-*`）改挂到正式影片、无损迁移用户收藏/进度/评分/笔记并清理已无片源的旧空壳条目（绝不删硬盘文件），同步新增「修复历史空壳」一键对账；② **管理工作台新增独立「任务日志」中心**（刮削中心与详情页重刮条均可一键直达），聚合刮削、收件箱、自动入库、字幕与后台维护任务，支持按分类/状态/关键词筛选、展开完整分步明细（解析番号 → 逐源命中/耗时/报错 → 封面剧照 → 文件归并与空壳清理）、直跳影片及一键复制详情，日志表自带 1,000 条滚动上限清理。

### Upgraded & Fixed (纠偏重刮自动归并片源与清理空壳 + 统一分步「任务日志」中心)
- **纠偏归并与历史空壳修复 (`server/scraper/triage.py`, `server/api/v1/m2_router.py`, `tests/test_wave123_backend.py`)**:
  - `TriageInboxService` 新增 `_relink_file_to_item()` 并在 `fix_with_number`、`batch_action('retry')`、`resolve_cluster`、`rescrape_item` 全部接入：自动改挂 `catalog_sources`、无损迁移 `user.db` 个人记录、删除已无片源的旧空壳条目，并刷新分组与首页缓存；
  - 新增 `reconcile_resolved_triage()` 与 `POST /api/v1/triage/reconcile`，可一键修复此前已标记 `resolved` 但文件仍滞留在旧错号空壳的历史条目。
- **统一「任务日志」持久化与聚合视图 (`server/domains/task_logs.py`, `server/db/schema.py`, `server/context.py`, `apps/web/src/components/admin/TaskLogsPanel.tsx`, `apps/web/src/pages/AdminConsolePage.tsx`, `apps/web/src/components/admin/ScraperCenterPanel.tsx`, `apps/web/src/pages/DetailPage.tsx`, `apps/web/src/api/averaV1.ts`, `packages/api-schema/openapi-v1.json`)**:
  - 新增 `task_logs` 表（自动滚动保留最新 1,000 条）与 `TaskLogService`，提供 `GET /api/v1/tasks/logs`（聚合 `task_logs`、`ingest_pipeline_jobs`、`caretaker_runs`、`subtitle_auto_tasks`）与 `DELETE /api/v1/tasks/logs`；
  - 管理工作台新增「任务日志」独立页签与 `TaskLogsPanel.tsx`，支持分类/状态/搜索筛选、分步时间线展开、一键修复历史空壳、直跳影片与复制日志详情。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 20:22)

> 影响前序版本：① **影片详情页新增「快捷重新刮削与原地纠偏归并」**：遇到未刮削成功或档案缺失的影片时，详情页自动展开内联纠偏重刮条并按最新规则预填猜中番号（如 `SHKD-675`），支持一键「立即刮削」、回车提交、记住站点前缀、实时加载与失败原因行内提示，刮中后自动把原文件、收藏、进度与笔记无损归并到正式影片并清理空壳条目；② 详情页右上角原「刷新信息」整合升级为「重新刮削」（随时可对任意影片展开联网重刮，原零联网缓存重算保留在面板内「仅重算缓存」），并彻底修复无封面/加载失败时的浏览器破图占位。

### Upgraded & Fixed (影片详情页一键纠偏重刮、无损归并正式档案与无封面占位修复)
- **后端详情重刮提示与原地归并 (`server/compat/router.py`, `server/scraper/triage.py`, `server/api/v1/m2_router.py`, `packages/api-schema/openapi-v1.json`, `tests/test_wave123_backend.py`)**:
  - `GET /api/item/{item_id}` 下发 `needs_scrape`、`suggested_number`（实时套用最新番号解析器自动建议标准番号）与 `triage_reason`；
  - 新增 `POST /api/v1/items/{item_id}/rescrape` 与 `TriageInboxService.rescrape_item()`：支持手填或自动识别番号联网重刮、可选学习站点广告前缀；命中新正式番号（如 `NONSTD-*` → `SHKD-675`）时自动迁移全部 `catalog_sources` 及用户收藏/进度/评分/影评/批注等个人记录、销账收件箱并清理孤立空壳条目，同步刷新分组与首页缓存。
- **详情页内联重刮卡片与破图占位修复 (`apps/web/src/pages/DetailPage.tsx`, `apps/web/src/api/averaV1.ts`, `apps/web/src/types/amane.ts`)**:
  - 未刮削影片自动展示内联纠偏重刮条（带绿色「自动识别」徽标、预填番号、回车提交、旋转加载态、`role="alert"` 行内错误提示与合并自动跳转）；
  - 右上角提供常驻「重新刮削」切换按钮，面板内保留「仅重算缓存」；封面/背景图缺失或加载失败时改用暗夜玻璃占位与氛围渐变，彻底消灭浏览器破图图标。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 20:09)

> 影响前序版本：首页「片库」区域的大类卡片、我的分组卡片与经典文件夹卡片全面升级为**杂志风暗夜玻璃三联海报扇面卡**：① 后端取图改优先挑选带竖版海报与评分/演员资料的精选作品（每张卡最多 3 张且跨大类自动去重，不再拿随机横图大脸或白底 Logo 糊满整卡）；② 前端按 10 套大类主题光晕色系呈现「左侧主题徽标与标题 + 右侧 3 张竖版海报斜角叠放扇面（悬停轻舒展）+ 底部玻璃倒影」，无海报类目（如小视频）自动展示精致暗夜玻璃徽章舞台，用户手动上传的自定义封面与海报动图仍保持整卡优先展示。

### Upgraded (首页大类、分组与文件夹封面视觉重构与后端精选海报取图)
- **后端精选竖版海报与去重 (`server/compat/router.py`, `tests/test_wave123_backend.py`)**:
  - `compat_home` 对 `libraries` 与 `content_categories` 扩大候选采样池至每类最新 120 部，按「跨卡去重 → 有竖版海报 → 有评分/演员」精选最多 3 张竖版 `thumb_md` 海报（仅在无竖版海报时回退 `fanart`），并透传 `has_custom_cover`（支持 `cat-<key>` 与 `lib-<id>` 自定义封面覆盖）。
- **首页杂志风三联扇面倒影卡片 (`apps/web/src/components/media/CategoryCoverCard.tsx`, `apps/web/src/pages/HomePage.tsx`, `apps/web/src/types/amane.ts`)**:
  - 新增 `CategoryCoverCard` 组件，内置 10 套大类/分组/文件夹暗夜主题光晕基因，支持 3/2/1 张海报渐进斜角扇面、0 海报双层玻璃图标徽章、自定义整卡封面与底部倒影，统一接入首页内容大类、我的分组与经典文件夹网格并保留管理员悬停改封面菜单。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 19:53)

> 影响前序版本：首页顶部英雄横幅升级为**横竖图自适应零裁切舞台**：① 废除原先把所有图片强塞进 `aspect-video` + `object-cover` 居中导致上下双重裁切的做法，横图（16:9 剧照与 3:2/1.49:1 横版全封套）改按真实自然比例贴右完整展示并左缘柔光羽化；② 遇到竖版海报或方图（宽高比 `< 1.25`）时自动切换为「氛围光柔焦底 + 右侧完整无裁切浮雕立卡」，彻底杜绝砍头切底，同时为右上角「挑片范围 / 换一批」胶囊加暗色磨砂底提升亮图可读性。

### Refined (首页英雄横幅横竖图自适应零裁切)
- **首页英雄横幅零裁切适配 (`apps/web/src/pages/HomePage.tsx`)**:
  - 实时读取并缓存每张横幅图的自然宽高比 `naturalWidth / naturalHeight`，固定桌面端影院高度（`380px/410px`）避免轮播跳动；
  - 横图走 `h-full w-auto object-contain object-right` + 左侧羽化蒙版；竖图/方图自动切换右侧居中浮雕立卡（避开右上角按钮、零裁切、光学描边与投影）；移动端同步做横竖图完整自适应。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 19:45)

> 影响前序版本：① 新增 **AVBase（DMM/FANZA 结构化数据）** 作为默认开启的 T0 主源（实测无 Cloudflare 拦截、稳定返回标题/演员/厂牌/封面/高清剧照/预告片），并将频繁触发 Cloudflare 人机验证盾的 **R18.dev** 默认降级为关闭的 T1 可选源（保留一键按需开启，不尝试绕过人机验证，已有库升级自动平滑迁移并清除旧熔断红灯）；② 全面加固 **JavDB** 稳定性（会话与 `over18=1` Cookie 复用、1.8s 线程安全节流、多域名自动故障切换、偶发限流自动退避、单条登录受限详情页不再连累全源熔断）；③ 区分偶发 403/429 限流与硬 Cloudflare 盾（非 CF 403 不再一碰即熔断，熔断退避缩短至 30s/2m/5m/15m），且数据源页已停用源不再显示陈旧报错与复位按钮。

### Upgraded & Fixed (JavDB 抗 403 限流加固 + 新增 AVBase T0 结构化主源替代易触 CF 盾的 R18.dev)
- **JavDB 会话节流与镜像切换 + 新增 AVBase T0 结构化适配器 (`server/scraper/adapters.py`, `server/scraper/engine.py`, `server/scraper/circuit_breaker.py`)**:
  - `SourceBlockedError` 新增 `is_cloudflare` 标记并同步检测 `cf-mitigated` 响应头；`engine.py` 仅对硬 Cloudflare 盾立即熔断，非 CF 403/429 走常规 2 次阈值；`BACKOFF_STEPS_SEC` 调整为 `(30, 120, 300, 900)`；
  - `JavDBAdapter` 新增线程安全 1.8s 请求节流、单会话复用 `over18=1` / `locale=zh` Cookie、全域名故障切换、搜索非 CF 403/429 单次退避重试，以及登录受限详情页非 CF 403 静默回退 `None` 不触发全源熔断；
  - 新增 `AVBaseAdapter`（`tier=0`，解析 `__NEXT_DATA__` 结构化 JSON，映射标题/发行日/时长/演员/标签/厂牌/系列/导演/封面/剧照/预告片）并注册至默认适配器链。
- **默认规则包平滑升级与数据源面板降噪 (`server/scraper/default_rules.json`, `server/scraper/rule_packs.py`, `apps/web/src/components/admin/ScraperCenterPanel.tsx`, `tests/test_wave123_backend.py`, `tests/test_m2_scraper_and_quality.py`)**:
  - `default_rules.json` 升级至 `2026.12.13.1`：新增 `avbase` T0 主源并注入全部相关 `field_priority` 链路，将 `r18dev` 调整为默认停用的 T1 可选源；`RulePackManager._load_or_seed()` 自动为老库无损合入 `avbase`、迁移 `r18dev` 并清理其陈旧熔断状态；
  - `ScraperCenterPanel.tsx` 已启用源排前、已停用源隐藏陈旧报错与复位按钮。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 19:31)

> 影响前序版本：① 全站彻底清理 `XX与XX` / `XX / XX` 杂糅胶囊，按单一职责清晰拆开并保留 100% 旧深链兼容：**影片详情页**拆为 6 个独立页签（`概览 / 剧情章节 / 剧照 / 高光 / 文件 / 评价`）；**我的**拆为 6 个独立入口（`收藏 / 片单 / 足迹 / 统计 / 天梯榜 / 设置`），足迹扁平展开告别三层套娃，设置拆开 `外观 / 账号 / 投屏 / 关于`；**管理工作台**拆为 7 个独立页签（`总览 / 片源 / 洗版清理 / 刮削 / AI 模型 / 字幕 / 系统`），刮削中心子标签同步精简为 `数据源 / 镜像代理 / 自动入库 / 清洗规则`；首页、发现、统计报告、订阅池、高级筛选、播放页等处散落组合胶囊同步收口；② **番号解析与待确认收件箱**彻底修复三类真实脏文件名解析缺陷（`[LTX]team073.HD_` 被广告域名正则误吞、`HMN-7880.11.2LtX` 多吃 LTX 版本号首字符、`SONE-2001発` 多吃日文量词），修复批量重刮查询不存在列导致的静默失败，并重构收件箱界面层次、自动预填猜中番号、单条私藏/忽略与「纠偏重刮」实时加载动画及行内成败反馈。

### Upgraded & Fixed (全站单职责胶囊重构 + 番号解析三类实机缺陷修复 + 待确认收件箱交互升级)
- **番号解析引擎与收件箱后端修复 (`server/db/canonical.py`, `server/scraper/triage.py`, `tests/test_wave123_backend.py`)**:
  - `_AD_PREFIX_RE` 收敛至真实站点顶级域名白名单，彻底避免 `.HD_` / `.UC_` / `.SUB_` 被当成域名吞掉 `TEAM-073` / `SNIS-956` / `SHKD-675`；新增 `_LTX_SUFFIX_RE` 与 `_COUNTER_RE` 精准剥离紧贴番号的 `0.11.2LtX` 版本号（保留 `LTX` 标签）与日文量词（如 `1発`）；
  - `TriageInboxService.list_items()` 实时套用最新解析器补齐 `guessed_number`、`auto_suggested`、`fix_hint`、`file_name` 与 `folder_name`；修复 `batch_action('retry')` 查询不存在列 `guessed_number` 的 SQL 报错并优先使用最新解析出的标准番号，返回最多 5 条失败摘要；`fix_with_number()` 失败时透传 `error` / `reason_human`；`list_clusters()` 补齐 `.la` 等域名后缀聚类。
- **全站单职责胶囊拆分与待确认收件箱交互打磨 (`apps/web/src/pages/{DetailPage,MinePage,AdminConsolePage,HomePage,RadarPage,AdvancedFilterPage,PlayerPage,DiscoverPage}.tsx`, `apps/web/src/components/admin/{ScraperCenterPanel,ScraperQualityOrganizerPanels,MigrationWizardPanel,SubtitleWorkbenchPanel}.tsx`, `apps/web/src/components/mine/StatsAndReportView.tsx`, `apps/web/src/components/settings/AccountSelfServicePanel.tsx`, `apps/web/src/api/averaV1.ts`)**:
  - 详情页 4→6、我的 5→6（独立「天梯榜」、足迹扁平、投屏/关于分离）、管理台 5→7（片源/洗版清理分离、AI 模型/字幕分离）、刮削中心子标签全部告别 `XX与XX`，旧 `?tab=` / `?sub=` 路由 100% 自动兼容；
  - 待确认收件箱新增全库搜索、原因筛选、50 条分页、自动预填猜中番号与绿色「自动识别」标签、每行「纠偏重刮」回车提交 + 旋转加载态 + 行内真实错误/成功反馈 + 一键私藏/忽略按钮，批量按钮显示勾选数、禁用态与准确成功/未命中播报。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 12:19)

> 影响前序版本：本次面向「旧版已打磨细节全量回溯补齐」覆盖全站 12 大模块，带来以下行为与界面升级：① **播放页**支持 `?key=` 精确选版、记住各片所选版本/字幕与画面比例切换（适应/铺满/16:9），桌面端 `libmpv` 静音/音量/倍速/字幕与定时进度上报全链路接通，本地盘自动后台生成进度条悬浮预览雪碧图（云盘零扫描）；② **详情页**彻底修复「投屏直链 404」与「外部播放器 401」，字幕弹窗支持设为默认/删除及当页直接输入 JAV字幕验证码，剧照支持爱心收藏与「找相似」，影评支持行内编辑/删除与链接自动识别；③ **视觉小说**修复三联截帧时间戳始终相同的问题、默认优先秒开已缓存正文，并补齐书页滚动章节追踪与 HTML/Markdown/TXT 导出；④ **短视频刷一刷**修复演员 ID/实时滚动字幕/跳过与完整观看升温反馈/拖动进度条与无限续刷；⑤ **首页 / 片库 / 搜索 / 演员**补齐首页片库封面上传与海报做动图、英雄横幅挑片范围与续播、片库三档列数缩放、搜索拼音/别名高亮、演员无限翻页与全套体态资料筛选、演员详情评分/参演系列/雷达收齐进度条与全来源写真删除；⑥ **我的 / 统计报告 / 梯队排行**补全观影热力日历、片内热度/弃看留存曲线/吃灰与冷落三份失落报告、完整观影历史（搜/排/续播/清空）、智能片单与片段精选点开浏览与删除、标签一键隐藏，以及梯队排行多类型混搭、真实头像/海报渲染与一键导出 PNG 分享图。

### Upgraded & Fixed (旧项目已打磨细节全量回溯对账与三波全栈补齐)
- **Wave 1 后端底座、算法与接口补齐 (`server/ai/palette.py`, `server/ai/subtitles.py`, `server/ai/search_and_curate.py`, `server/ai/shorts.py`, `server/domains/media_experience.py`, `server/domains/discovery.py`, `server/domains/search_stats_tier.py`, `server/domains/query_builder.py`, `server/compat/m35_compat.py`, `server/compat/router.py`, `server/api/v1/{router,m3_router,m35_router}.py`, `server/context.py`, `tests/test_wave123_backend.py`)**:
  - **主色调与本地路径注入**：`PaletteExtractor` 注入 `assets_dir` 与 `local_resolver`，本地无图时不再以 fallback 粉色污染 `media_palettes`；`Home` 英雄横幅同步下发 `palette` 与用户续播 `position/duration`；
  - **预览雪碧图与抽卡/动图修复**：`media_experience.py` 注入 `local_resolver` 并补齐本地盘限速异步 ffmpeg 预览雪碧图生成（`PREVIEW_VERSION=3`，云盘跳过）；修复 `get_stills_gacha` 按 `scope` 先过滤再随机且兼容 dict/list 剧照格式；修复 `build_facet_cover_gif(kind="library")` 精准关联目标库影片，上传/生成/恢复封面后即时清理首页快照缓存；
  - **字幕解包与视觉小说**：移植 `unwrap_subtitle_archive()`（自动解压 ZIP 压缩包字幕）及 MicroDVD `.sub` / SAMI `.smi` 解析；补齐 `auto=1` 优先读缓存、`has_cached_story` 与服务端 `GET /api/user/story/{item_id}/export`（`html/md/txt` + `plot_only`）；
  - **投屏直链、历史与演员筛选**：修复 `compat_cast_link` 跨片误复用旧 token 与 `compat_cast_cover` 封面字段（`meta_override.cover`）；补齐 `DELETE /api/user/history` 全清空及历史 `my_rating / collection_ids`；扩展 `list_actors` 全套体态/生日/出身地/有图筛选及主名/前缀/别名相关性排序；`get_actor_detail` 下发 `radar_progress`；`delete_actor_gallery_url` 支持全来源写真删除拉黑；
  - **推荐、片单、短视频、统计与梯队排行**：每日推荐加入演员/系列/前缀多样性上限与具体证据理由；口味画像与 `/api/v1/ai/taste` 改读真实保存的每日配置与隐式衰减信号；短视频修复重复 `actor_id: 0` 并透传 `cues/palette/wave_slot/hardsub/chapter_title/file_key` + 70/30 亲和力加权采样；统计报告修复日期范围、分片查询消除 `[:500]` 截断、补齐真实 `actor_id` 与无感重建权限；梯队排行补齐非影片实体真实头像/海报、性别/日期/收藏/厂牌/标签/系列条件与排除未评分计数；搜索未命中补齐真实词干候选；`UnifiedQueryBuilder` 补齐原生 SQL `exclude_director`；智能片单/片段精选补齐完整 CRUD、条目详情与权限校验。
- **Wave 2 播放、短视频、详情与视觉小说前端对齐 (`apps/web/src/pages/{PlayerPage,ShortsPage,DetailPage,StoryModePage}.tsx`, `apps/web/src/api/{client,averaV1}.ts`, `apps/web/src/types/amane.ts`)**:
  - **播放页**：打通 `?key=f<id>` / `stream-choice` 版本切换、桌面 `libmpv` 全指令与定时进度回传、本地外挂字幕加载与记忆、画面比例切换与预览雪碧图生成中自动轮询；
  - **短视频**：签名播放/封面 URL、随播放进度滚动的字幕（自动避让硬字幕）、快滑/看完/喜欢/跳正片升温回传、可拖进度条、双击比心、滚轮切条与无限续刷；
  - **影片详情页**：投屏直链改走 `POST /api/user/cast/link`（支持直链/封面/字幕与重新生成）、外部播放器用签名直链、高光轮询与自选删除、剧照单张收藏与找相似、影评行内编辑/删除/自动链接、版本选择记忆、字幕弹窗默认设置/删除与内嵌 JAV字幕验证码；
  - **视觉小说**：修复 `parseFrameMs` 正则使三联帧时间准确独立并可点跳、首开自动秒读缓存、书页滚动自动同步章节进度、顶部按章节时长加权分段条与 HTML/Markdown/TXT 导出菜单。
- **Wave 3 演员、首页、片库/搜索、统计与榜单前端对齐 (`apps/web/src/pages/{ActorsPage,ActorDetailPage,HomePage,LibraryPage,MinePage,RadarPage,AdvancedFilterPage}.tsx`, `apps/web/src/components/mine/{StatsAndReportView,TierListView}.tsx`, `apps/web/src/components/overlays/GlobalOverlays.tsx`)**:
  - **统计与榜单**：修复 53×7 观影热力日历与连续天数汇总，补回「片内热度 / 弃看留存曲线 / 吃灰与冷落」三份报告、全局时间窗与标签一键隐藏；梯队排行补齐多类型混搭、性别/发行日期条件、真实头像与海报卡片、演员直跳及 Canvas 一键导出 PNG 分享图；
  - **我的与历史**：补全可搜/可排/可续播/可清空的「观影历史」，智能片单与片段精选支持展开看片与删除，收藏夹支持行内改名与「未归类收藏」，影评支持跳转与删除，口味区补齐探索比例滑杆与年代/番号前缀偏好；
  - **演员、首页、片库与搜索**：演员列表改无限加载 + 10 项排序 + 折叠体态筛选；演员详情补星级评分、参演系列、分页搜索作品、雷达进度胶囊跳追更与全来源写真删除；首页补片库封面上传/海报做动图/恢复默认与英雄挑片范围；片库补三档列数缩放与完整排序；全局搜索补拼音/别名高亮与一键跳片库全量结果。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 11:00)

> 影响前序版本：① 「发现」页视觉画廊入口文案告别陈旧的「按光影画风逛片 / 霓虹雨夜、暖光胶片 / 氛围频道」，准确同步为「视觉画廊 / 主题频道 / 按画面题材、穿搭造型与场景氛围逛剧照」；同时为 `/api/user/plot-tags`（及 `/api/user/ai/plot-tags`）补齐去重实景 16:9 封面 `cover` / `covers` 与真实台词引语 `hook_quote`，彻底消除发现页「热门剧情桥段」4 张黑底无图卡片；② 按「第一性原理 + 任天堂式低门槛高上限」彻底重构 `我的`（`MinePage.tsx`）、`订阅池与追更`（`RadarPage.tsx`）与 `高级筛选`（`AdvancedFilterPage.tsx`）三页：我的页由 9 拥挤标签收敛为个人档案顶栏 + 5 清晰支柱并保留全部旧 `?tab=` 深链；订阅池由 5 层堆叠工具栏收敛为 3 清爽视图（`追更雷达 | 待审池 | 已忽略`）+ 卡片/滑卡内切换 + 16:9 视觉卡片 + 全中文化文案；高级筛选修通「多演员/阵容人数与其他筛选条件互斥丢条件」的长期缺陷，统一走全维交集查询并新增 5 个一键场景配方与极简 3 字段「保存为分组」。

### Upgraded & Fixed (发现页视觉画廊与桥段实景封面修复 + 我的/订阅池/高级筛选任天堂式 UX 重构)
- **发现页视觉画廊文案纠偏与热门剧情桥段实景封面 (`server/ai/subtitles.py`, `server/compat/m35_compat.py`, `apps/web/src/pages/DiscoverPage.tsx`, `tests/test_wave123_backend.py`)**:
  - `list_plot_tags_summary` 批量 SQL 聚合 Top 60 剧情桥段对应不重复 16:9 `fanart` / `poster` 并经签名函数输出 `cover`、`covers` 及真实 `hook_quote`（120s 内存缓存、零 N+1）；
  - `DiscoverPage.tsx` 同步「视觉画廊 / 主题频道」文案，并为第 02 章下方 4 张「热门剧情桥段」卡片补齐区块标题、去重实景图、作品数徽标与台词钩子。
- **「我的」个人中心重构 (`apps/web/src/pages/MinePage.tsx`)**:
  - 废除 4 块冰冷 KPI 盒与 9 枚换行标签，重构为个人档案英雄条（可点击内联计数 + 偏好入口）+ 5 大清晰支柱（`收藏`、`片单`、`足迹`、`画像与榜单`、`偏好与账号`）；
  - 新建表单收纳于 `+ 新建` 展开态；「高光与笔记」采用二级胶囊切换；口味偏好行可直接跳片库对应筛选；100% 保留旧 `?tab=` 路由兼容。
- **「订阅池与追更」降噪重构 (`apps/web/src/pages/RadarPage.tsx`)**:
  - 整合为 `追更雷达 | 待审池 | 已忽略` 3 主标签，在 `待审池` 内提供 `卡片 | 滑卡` 切换，工具栏由 5 层压缩至 2 行；
  - 移除「墓碑台账」「manual_mcp」等工程术语，升级 16:9 影院风卡片、按需展开的批量勾选与频道规则抽屉，并支持已忽略记录搜索恢复。
- **「高级筛选」统一多维交集引擎与一键配方 (`apps/web/src/api/client.ts`, `apps/web/src/pages/AdvancedFilterPage.tsx`)**:
  - `fetchBrowse` 新增 `actorIds`（`actor_id=1,2,...`）透传，彻底修复选演员或阵容人数时切走 `fetchCastFind` 导致其它筛选条件失效的问题，现支持演员 + 阵容 + 多标签 + 大类 + 观看状态 + 角标 + 评分 + 年份 + 厂牌/系列/导演全维真交集；
  - 新增 5 个高频一键配方（高分未看中字 / 单女精品 / 近两年新作 / 破解无码 / 双女共演）、折叠式高级维度区、已选条件可点叉胶囊与 3 字段「保存为分组」弹窗。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 10:33)

> 影响前序版本：① 新增低优先级演员写真后台预热守护（服务启动 15 秒后按「收藏演员 → 雷达追更 → 库内作品数 Top 80 女演员」自动礼貌预热，遇用户主动打开演员页立即礼让），同时将单次按需补图提速 3–4 倍（SNS 异步不阻塞 + 12 并发下载 + 凑齐张数/14s 超时立即取消慢链提前退出 + 1.5s 前端轮询）；② 彻底堵死公开图源混入无关新闻/政治/拍卖商品图漏洞（如新闻页侧栏特朗普/科技资讯/二手拍卖图）：改用双引号精确锁名检索、逐条校验结果标题与来源页必须命中演员名/别名/官号、拦截新闻/拍卖/电商/图库噪声域名，并接入容器内置 OpenCV 人脸检测门控（仅保留 1–2 张清晰人像），且自动清理此前已误入库的黑名单图源照片。

### Upgraded & Fixed (演员写真后台智能预热 + 按需补图 4 倍提速 + 三重纯净度门控彻底杜绝串图)
- **后台智能预热与 4 倍提速 (`server/domains/discovery.py`, `server/app.py`, `apps/web/src/pages/ActorDetailPage.tsx`)**:
  - 新增 `actor_photo_prewarm` 持久化预热记录表与 `start_gallery_prewarm()` 守护线程（仅生产运行态启用，启动让出 15s，按收藏/追更/高频女演员优先级逐位礼貌预热、7 天内不重复尝试、用户主动访问自动让路）；
  - `gallery_fetch` 改为 SNS 异步识别 + 12 并发下载 + 5s 单图超时 + 凑满目标张数或 14s 预算即 `shutdown(wait=False, cancel_futures=True)` 提前结束，不再干等死链。
- **三重纯净度门控 + 历史误抓自动清洗 (`server/domains/discovery.py`, `tests/test_wave123_backend.py`)**:
  - 检索词双引号精确锁名并优先纳入已认证 SNS 官号；结构化解析 Yahoo `__NEXT_DATA__` 与 Bing JSON 结果的 `title / purl / murl`，强制命中演员名/别名/官号并过滤新闻政治、拍卖商品、电商与通用百科占位图；
  - 接入 OpenCV `haarcascade_frontalface_alt2` 人脸门控（网络补图强制要求 1–2 张清晰人像）；`_prune_duplicate_gallery_rows` 同步自动清除此前误存的黑名单外链写真。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 10:24)

> 影响前序版本：① 打开任意演员详情页时，若该演员本地高清写真不足 18 张，后台现直接静默自动多源补齐并去重（无需手动点「一键铺满」按钮，前端每 2.5s 自动轮询直至铺满并同步刷新官方 SNS 与衣橱，同时保留 6 小时冷却与最多 2 路并发护栏）；② 演员详情页区块标题精简去冗：「生活化写真墙」改为「写真」，「精选剧照墙」改为「剧照」并移除多余引导副标题。

### Refined (演员写真打开即自动铺满 + 标题极简化)
- **访问演员页自动后台铺满写真墙 (`server/domains/discovery.py`, `apps/web/src/api/client.ts`, `apps/web/src/pages/ActorDetailPage.tsx`)**:
  - `list_actor_gallery` 新增 `auto_fill` 与 `warming` 状态返回：本地已存写真 `< 18` 张时自动经 `_kick_gallery_autofill`（2 路并发信号量 + 6 小时冷却）在后台调用 `gallery_fetch(limit=36)` 边下载边去重落盘；
  - `ActorDetailPage.tsx` 接入 `fetchActorGalleryState`，`warming` 期间每 2.5 秒自动无感刷新画廊，完成后自动同步刷新官方 SNS 与人设衣橱。
- **标题极简化 (`apps/web/src/pages/ActorDetailPage.tsx`)**:
  - 区块标题与操作文案统一精简为「写真」（操作：刷新 / 上传 / 链接）与「剧照」（操作：换一批）。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 02:17)

> 影响前序版本：① 首页下方「最新片架」现在与顶部「大类与分组 / 经典文件夹」视图开关实时联动（切「大类与分组」时下方同步按内容大类与已置顶智能分组展示最新片架，切「经典文件夹」时按物理/网盘目录展示）；② 演员「生活化写真墙」彻底改为自然比例多列瀑布流震撼写真墙，默认补图上限从 8 张扩容至 36 张（聚合 gfriends 全别名 + Yahoo Japan / Bing 高清写真与生活照源并自动剔除 DVD 封套），引入全图+中心裁切 dHash 与 HSV 色卡联合持久化去重表并自动清理历史重复记录，同时自动从 AVBase 补齐官方认证 X / Instagram 账号；③ 「人设衣橱」从 12 套扩容至 24 套细分化人设风格（新增兔女郎派对、空姐制服、旗袍华服、婚纱礼服、辣妹潮搭、巫女修女、紧身战衣、蕾丝居家、约会私服、偶像舞台、温泉浴袍、幻想角色），并完整接入零 ML 下的 64 维剧照视觉特征拆解、单张剧照画风标签分类、连拍去重与「视觉画廊 / 找类似画面」全链路修通。

### Upgraded & Fixed (首页大类片架联动 + 演员多源写真瀑布墙与彻底去重 + 24 风格人设衣橱与剧照视觉风格拆解全量回归)
- **首页下方片架随「大类与分组 / 经典文件夹」视图实时联动 (`server/compat/router.py`, `apps/web/src/types/amane.ts`, `apps/web/src/api/client.ts`, `apps/web/src/pages/HomePage.tsx`)**:
  - `compat_home` 新增单次批量查询的 `category_rows`（按全部非空内容大类 + 最多 6 个已置顶非私密智能分组生成最新片架），并保留经典 `rows` 兼容；
  - `HomePage.tsx` 将 `activeMode` 提升至组件级，切换「大类与分组 / 经典文件夹」时同时切换顶部卡片与底部横排片架及「查看更多」跳转路由（`/library?ct=...`、`/library?group=...`、`/library?lib=...`）。
- **演员「生活化写真墙」多源扩容、双重感知彻底去重与 AVBase 官方 SNS 自动补齐 (`server/domains/discovery.py`, `server/compat/m35_compat.py`, `apps/web/src/api/client.ts`, `apps/web/src/pages/ActorDetailPage.tsx`)**:
  - 新增 `actor_photo_fingerprints` 持久化指纹表与「全图 dHash + 中心 76% 裁切 dHash + 20 维 HSV 色卡余弦」联合判重（彻底消除本地已存、头像、gfriends 跨厂牌裁切/重压缩副本重复，同时避免不同造型同站姿误删），并在补图前自动清理历史重复入库行；
  - `gallery_fetch` 默认目标提升至 36 张（上限 60 张），8 线程并发聚合 `gfriends`（主名+全别名最多 60 项）+ `Yahoo Japan` / `Bing` 公开高清写真/生活照源（过滤 DVD 封套、小缩略图与占位图）+ Wikimedia，并自动从 AVBase 公开页补齐并缓存认证 X / Instagram 官号；
  - `ActorDetailPage.tsx` 升级为自然纵横比多列瀑布流写真墙（默认展开 24 张 + 展开全部），支持高清张数徽章与「一键铺满写真墙」。
- **24 风格「人设衣橱」扩容 + 完整剧照视觉风格拆解与视觉画廊/以图找图全链路修通 (`server/ai/vision.py`, `server/compat/m35_compat.py`)**:
  - `WARDROBE_PROFILES` 由 12 套扩容至 24 套精细人设风格并校准对应衣着/肤色/光影双门控，扫描范围扩至前 5 张剧照、最多展示 24 组衣橱；
  - `index_item_stills` 与 `_analyze_actor_stills_batch` 完整接入 64 维 HSV+空间网格视觉向量（`local-hsv64-v1`）、`_classify_still_styles`（暖光居家 / 霓虹夜景 / 清冷通勤 / 日系柔光 / 暗调胶片 / 高饱和艳丽 / 纯白极简 / 复古暖调 / 人物特写）、连拍去重（余弦 `> 0.965`）与占位废图剔除；
  - 彻底修复 `GET/POST/DELETE /api/user/visual-channels`、`GET /api/user/visual-channels/{id}/stills`（支持数字 ID 查询、单次全库扫描生成真实双图封面与数量、返回带 `url` 与 `style_tags` 的单张最佳匹配剧照）及 `POST /api/user/stills/similar`（64 维视觉余弦 + 外挂 ML 优先 + 跨片召回）。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 01:33)

> 影响前序版本：① 演员详情页「生活化写真」「官方 SNS」「人设衣橱」全面按旧版 `amane-harmony` 1:1 源码直迁：新增 `gfriends` 32,000+ 演员自动匹配与一键本地落盘补图（四重去重 + 服务端代理防破图）、全员自动生成公式百科/X/Instagram 查询入口与官号绑定，以及 12 套精准词典 + 着装期视觉双门控 + 2:3 竖版人物精裁的「人设衣橱」与「剧照 | 对应作品」双视图相册弹层；② 订阅页默认首屏切回「演员发售雷达」并 1:1 复刻旧版 AVBase（`__NEXT_DATA__`）→ JavDB → JavBus → r18.dev 四源全履历引擎、多因子合集/VR 噪音漏斗、异步同步诊断横幅与高清画报缺片墙/预览弹层；③ 网盘监控彻底废除仅检顶层目录方案，升级为支持 4 层嵌套的「热点前沿（15 分）+ 单线程限速冷树游标环 + 自适应延迟退避 + 可选重点目录置顶」分层全深守护引擎。

### Restored & Upgraded (1:1 直迁旧版生活写真/SNS/2:3人像衣橱/四源画报雷达 + 网盘分层全深防风控轮巡)
- **生活化写真自动拉取 + `gfriends` 32,000+ 索引 + 官方 SNS 自动查询 (`server/domains/discovery.py`, `server/ai/vision.py`, `server/compat/m35_compat.py`, `apps/web/src/pages/ActorDetailPage.tsx`)**:
  - 实现 `GET/POST /api/user/actors/{aid}/sns`（读取官号 + 持久化绑定 + 全员自动生成 `minnano-av` / X / Instagram 查询入口）；
  - 实现 `gfriends-index.json` 内存/磁盘 24h 双层缓存（主名 + 别名 O(1) 命中）、非阻塞 HEAD 验活与 URL/ETag/Content-Length/64-bit dHash 四重去重、`GET /api/user/vision/portrait`（含 `portrait_cache` LRU 清理与 SSRF 校验）、以及真实下载本地落盘的 `POST /api/user/actors/{aid}/gallery/fetch`。
- **1:1 旧版视觉人像 2:3 竖裁「人设衣橱」与双视图弹层 (`server/ai/vision.py`, `server/compat/m35_compat.py`, `apps/web/src/pages/ActorDetailPage.tsx`, `apps/web/src/components/overlays/GalleryDialog.tsx`)**:
  - 直迁 12 套 `WARDROBE_PROFILES`、`_detect_person_and_garment`（2:3 滑窗人物框选 + 躯干肤色/衣着视觉双门控，仅取封面与前 3 张着装期剧照，剔除合集与群演，并将「精修写真」「日常 · SNS」排入前排）；
  - 前端改为 2:3 竖版人像造型卡片 + 沉浸相册弹层（「剧照」2:3 竖版精裁网格 / 「对应作品」去重作品列表）。
- **1:1 旧版多源演员发售雷达与画报级缺片墙 (`server/ai/search_and_curate.py`, `server/compat/m35_compat.py`, `server/api/v1/m3_router.py`, `apps/web/src/pages/RadarPage.tsx`)**:
  - 直迁 AVBase（多页全履历 `__NEXT_DATA__`）→ JavDB（直连缓存 ID）→ JavBus → r18.dev 补全四级故障转移、节点指数退避熔断、多因子合集/VR 噪音漏斗、异步同步进度 `_SYNC_STATE` 与 `GET /api/user/radar/actor/{aid}`；
  - 前端默认进入画报级发售雷达（关注演员收集进度带、实时同步/故障诊断条、5 档精确分桶胶囊、高清封面缺片网格、带全部剧照与磁力嗅探的画报预览弹层、底部合集/VR 折叠核查与一键标正片）。
- **网盘分层自适应全深防风控轮巡 (`server/db/schema.py`, `server/ingest/pipeline.py`, `server/api/v1/router.py`, `apps/web/src/components/admin/ScraperCenterPanel.tsx`)**:
  - 新增 `cloud_dir_index` 持久化目录树索引（支持深入 4 层嵌套），按「热点前沿（15 分钟优先巡检）+ 冷树游标环（单线程限速 1.2s/次、每轮预算 35 目录）」滚动覆盖全盘，单次耗时 `> 2.5s` 自动降速退避，变动分支自动提权为热点并定向触发入库；新增 `PUT /api/v1/libraries/{key}/watch-hot-dirs` 支持可选置顶常放新片子目录。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-13 00:47)

> 影响前序版本：① 桌面/Web 端演员详情页移除「光影反差墙」（改回直觉流：演员档案含完整简介 → 生活化写真画廊 → 带预览图的人设衣橱 → 生涯曲线 → 剧照墙 → 参演作品 → 带头像共演）；② 首页横版槽位（英雄横幅、继续观看、大类/文件夹卡）正式切换为真实 16:9 横版 `fanart` 出图并升级为分栏影院英雄横幅，修复「继续观看」重复番号与竖图强裁，空库首次访问显示三步开箱引导；③ 首页 `/api/user/home` 与剧情标签改走索引与 30s/60s 快照缓存，加载耗时从数秒降至毫秒级；④ 刮削监控页移除裸露 `POST /notify` 命令卡，改为本地+网盘默认无感自动监控健康状态卡（网盘采用 30 分钟仅检顶层 `mtime` 零风控守护，下载器 Webhook 收纳进折叠高级区）；⑤ 字幕体检纳入已拆解章节与旧字幕记录、自动排除国产/网黄/漫剧等原生中文免补字大类并支持按大类分流字幕源，封堵“仅标题匹配给 100 分”漏洞（初筛封顶 82 分，正文已验严格置顶）；⑥ 视觉小说放宽最大输出上限至 4096、透出 Gemini 安全拦截告警、严禁将 LLM 失败兜底写入 `story_scripts` 缓存，同时确保正常小说永久缓存零额度复用；⑦ 彻底修复雷达同步 `AttributeError`、列名错配与订阅池判定别名，并在订阅页补齐添加 5D 追更与手动入池入口。

### Upgraded & Fixed (16:9 横版出图与影院首屏 + 首页毫秒提速 + 桌面演员详情重构 + Gemini 视觉小说与永久缓存 + 字幕分流与评分封顶 + 网盘无感低风控守护 + 订阅雷达全通)
- **16:9 横版出图修复、影院英雄横幅、继续观看精修与空库引导 (`server/api/v1/router.py`, `server/context.py`, `apps/web/src/components/media/MarkBadges.tsx`, `apps/web/src/pages/HomePage.tsx`)**:
  - 修复 `GET /api/v1/media/thumb/{item_id}` 在 `tier in ("orig", "fanart")` 时优先返回 `fanart_path` 且不做竖版裁剪；`sign_media_urls` 为 `thumb_orig` 切换至 `?tier=fanart&v=1`，自动击穿旧版竖图浏览器缓存；
  - `HomePage.tsx` 英雄横幅重构为「氛围虚化底 + 左侧文字区 + 右侧羽化 16:9 影院画幅」，消除巨幅拉伸大脸；`formatDisplayTitle` 自动去重与片名开头重复的番号；新增新用户空库「三步开箱」临时引导卡片（有库/有片自动隐藏）。
- **首页毫秒级加载提速 (`server/ai/subtitles.py`, `server/compat/router.py`, `server/context.py`)**:
  - `list_plot_tags_summary()` 改走 `media_plot_tags` + `plot_tags` 索引 SQL 与 60s 内存缓存，不再每次打开首页全表反序列化 9,701 条 `media_chapters` JSON；
  - `/api/user/home` 合并重复分库查询并增加 30s 按用户/权限隔离快照缓存（`fresh=1` 自动绕过）。
- **Gemini 视觉小说质量与永久缓存保证 (`server/ai/llm_core.py`, `server/ai/subtitles.py`, `apps/web/src/pages/StoryModePage.tsx`)**:
  - `MAX_OUTPUT_TOKENS_HARD` 提升至 `4096`；对 Gemini OpenAI 兼容接口支持 `reasoning_effort: "none"`（遇 400 自动剥离重试），并显式捕获 `content_filter` / `safety` 安全策略拦截返回人话切换建议；
  - `get_or_generate_story()` 严禁将已配置 LLM 失败后的章节摘要兜底落库缓存，自动清理历史上已污染的旧兜底缓存，同时确保 `novelized=True` 的完整小说永久落库复用；`StoryModePage.tsx` 新增降级告警条（含一键切模型跳转）与「已永久缓存 · 零额度秒开」标识。
- **字幕体检准确度、大类分流与评分漏网修复 (`server/ai/subtitles.py`, `server/ai/subtitle_providers.py`, `server/api/v1/m35_router.py`, `apps/web/src/components/admin/SubtitleWorkbenchPanel.tsx`, `apps/web/src/pages/DetailPage.tsx`)**:
  - `health_scan()` 完整识别 `subtitle_owned` / `subtitle_item` / `catalog_sources.has_external_sub` / `media_chapters(status='ok')`，自动将国产自拍/网黄/国产厂牌/AI 漫剧/小视频归为 `native_cn` 免补字，支持 `content_type` 筛选（JAV / 里番 / 欧美）；
  - 新增 `SubtitleCatProvider`（严格域名白名单），里番/欧美搜字幕自动跳过 JAV 专属源并改走 `xunlei` + `subtitlecat`；
  - Stage-1 标题初筛 `match_confidence` 严格封顶 `82` 分，Stage-2 正文并发验证扩容至前 `14` 条，排序保证 `score_kind == "full"`（正文已验）严格高于未验初筛项；`list_owned()` 按规范展示名去重缓存与本地旁挂双记录。
- **本地与网盘默认无感监控 + 清晰异常自愈 (`server/ingest/pipeline.py`, `apps/web/src/components/admin/ScraperCenterPanel.tsx`, `apps/web/src/api/averaV1.ts`)**:
  - 新增 `run_incremental_cloud_watch()`（默认每 30 分钟仅对网盘根与一级子目录做非递归 `stat` 变动守护，首次建基线不扫全盘、仅定向触发变动子目录，遇 FUSE/离线记录清晰人话诊断与修复指引）；
  - `ScraperCenterPanel.tsx` 替换裸 Webhook 卡片为「自动监控与目录健康」面板（含一键重试检测），原下载器 Webhook 收纳至折叠「高级联动」抽屉。
- **桌面端演员详情页重构 & 订阅雷达全链路修通 (`server/domains/discovery.py`, `server/ai/vision.py`, `server/compat/m35_compat.py`, `server/ai/search_and_curate.py`, `server/ingest/pool.py`, `apps/web/src/pages/ActorDetailPage.tsx`, `apps/web/src/pages/RadarPage.tsx`)**:
  - `ActorDetailPage.tsx` 移除光影反差墙，按「档案头卡（含出生地/标语/可展开简介）→ 生活化写真画廊（支持灯箱/上传/链接/删图/防破图）→ 带预览图的人设衣橱（点开看造型作品画廊）→ 生涯曲线 → 剧照墙 → 参演作品 → 带头像共演」重构；
  - 修复 `compat_radar_sync` 调用不存在方法 500 崩溃、`radar_subscriptions` 列名错配（`target_name` → `target_value`）、`follows` 字段缺失与 `pool.decide` 别名兼容；接入镜像池 + `r18.dev` 兜底；`RadarPage.tsx` 补齐 5D 追更订阅新增/删除与手动多番号入池。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 23:45)

> 影响前序版本：① 首页默认模块顺序调整为「英雄横幅 → 继续观看 → 每日推荐 → 片库与分组 → 各库最新」，并在现代大类/分组卡片与经典文件夹卡片上统一恢复底部海报倒影、修复「大类与分组 / 经典文件夹」切换按钮缺失与分库横轨标题空白；② 首页英雄横幅、海报、继续观看与演员头像全面切换为上半身优先取景（消除裁切砍头），继续观看卡片新增独立「详情」入口；③ 演员页默认视图改为「女演员 + 日本影片」大类隔离（可顶部一键切换欧美/国产/全部大类与男/女/全部性别），并修复身高/三围数字排序 500 崩溃；④ 完整直迁原版剧情拆解长提示词与 6 种官方文风视觉小说引擎（含双阶段「完整小说」架构圣经与长文精写）、两阶段字幕正文打分（含评分依据与连续空段缺漏封顶）、标准可读字幕命名（本地可写目录同步落盘）、多字幕确定性优选规则及演员别名模糊搜索与联想；⑤ 补通演员详情页「人设衣橱」「3D 反差翻转墙」「SNS」「雷达追更」以及剧情桥段、视觉频道、相似剧照、雷达同步等兼容路由。

### Restored & Fixed (原版拆解与六文风小说直迁 + 字幕两阶段评分命名与三源验证 + 演员别名搜索与详情生态 + 首页防砍头倒影顺序修复)
- **原版剧情拆解、六文风视觉小说引擎与多字幕优选 (`server/ai/subtitles.py`, `server/compat/m35_compat.py`)**:
  - 严格按 `AGENTS.md §3.2` 从原版 `plot_chapters/server_ext.py` 直迁完整剧情拆解提示词（`[--- 转场/静默 ---]` 场切标记、全量影片元数据、动态幕数指引、受控桥段词库、`max_tokens=4096`、`spoiler` 字段）与 6 种官方文风引擎（`ultimate` 双阶段 `v4_novel` 全局圣经 + 并行 360–560 字长文精写，及 `light_novel` / `diary_female` / `diary_male` / `noir` / `erotica` 5 种文风与 `frame_lines` 锚点）；
  - 固化多字幕确定性优选规则（`subtitle_choice` 手动首选 → 同目录视频同名中文旁挂 → 已入库中文字幕 → 外语字幕 → 本地非网盘内封软字幕）。
- **字幕两阶段综合打分、可读命名、本地落盘与三源诊断 (`server/ai/subtitle_providers.py`, `server/ai/subtitles.py`, `server/api/v1/m35_router.py`, `apps/web/src/pages/DetailPage.tsx`, `apps/web/src/components/admin/SubtitleWorkbenchPanel.tsx`)**:
  - 补全 `content_score()` 连续空段缺漏封顶（`seg_empty_run >= 3` 封顶 45 分）与完整中文评分依据，`score_candidates()` 并发 3 路按 `0.4 * meta + 0.6 * content` 实时升级搜索候选分；
  - `save_online_subtitle()` 改用标准可读命名（`{番号}.{语言}.{后缀}`），本地可写目录同步写入 `<视频同名>.<语言>.<后缀>` 旁挂（绝不覆盖已有非托管字幕），列表与台账不再暴露 24 位十六进制哈希文件名；
  - 修复 `SubtitleProvider._client` 代理通道名（`scraper_proxy`）、`v1_sub_captcha_post` 调用不存在 `submit_captcha` 崩溃、`SubtitleWorkbenchPanel` 读取 `providers` 字段与传递 `captchaId` Bug，并在弹窗透出三源实时状态与验证码跳转入口。
- **演员别名模糊搜索、大类隔离、排序修复与详情页衣橱/反差/雷达 (`server/domains/query_builder.py`, `server/domains/search_stats_tier.py`, `server/domains/discovery.py`, `server/ai/vision.py`, `server/compat/m35_compat.py`, `apps/web/src/pages/ActorsPage.tsx`, `apps/web/src/pages/ActorDetailPage.tsx`)**:
  - 将 `catalog.db.actors.aliases_json` 全面接入 `query_builder._expand_token_targets`、`search_stats_tier.suggest` 与 `reindex_pinyin`（搜「蕾」精准联想 `つぼみ` 并命中全部作品）；
  - `list_actors()` 支持 `content_type` 过滤并修复数值列排序 `TypeError`；演员页默认展示「日本影片 · 女演员」；
  - 补齐 `/api/user/actors/{aid}/{wardrobe,contrast-box,sns}`、`/api/user/radar/{follow,sync,state}`、`/api/user/plot-tags*`、`/api/user/visual-channels*`、`/api/user/stills/similar`，修复收藏分类 `favorite`/`isFavorite` 字段对齐与 `LibraryPage` `未看 4K` 筛选。
- **首页布局顺序、大类/文件夹切换、媒体库倒影与防砍头取景 (`apps/web/src/api/client.ts`, `apps/web/src/api/averaV1.ts`, `server/domains/preferences_qr.py`, `server/compat/router.py`, `apps/web/src/pages/HomePage.tsx`, `apps/web/src/components/media/PosterCard.tsx`)**:
  - 修复 `fetchHome` 漏透传 `content_categories` 与分库横轨缺 `title`/`id`、英雄横幅缺 `marks`/`has_chapters`/`has_story`；
  - 调整首页默认顺序为 `hero -> continue -> recommend -> libraries -> rows`，继续观看卡片增加独立「详情」按钮，全首页大类/分组/文件夹卡片统一恢复鸿蒙风格底部倒影，全站海报/横幅/头像统一上半身优先取景防砍头。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 23:18)

> 影响前序版本：管理工作台顶层分区由 4 项升级为 5 项——将「刮削与入库」正式升格为与「片库与清理」平级的独立主标签页（平铺入库流水、待确认收件箱、17 数据源与健康、镜像池与代理、自动化与网盘通知、字段优先级与去噪 6 大直达分区，并附 Cloudflare 人机盾拦截说明）；「片库与清理」聚焦片源大类配置、智能洗版回收站、本地更名落盘与图库瘦身。

### Upgraded (刮削与入库升格独立主标签页 + 片库与清理清爽归口)
- **管理工作台 5 大主分区 (`apps/web/src/pages/AdminConsolePage.tsx`, `apps/web/src/components/admin/ScraperCenterPanel.tsx`, `apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`)**:
  - 新增顶层主标签页 `刮削与入库`（`ScraperWorkbenchTab`），彻底解开原本挤在「片库与清理」下方的嵌套卡片，6 大刮削功能平级直达；
  - 对触发 Cloudflare 人机盾（`HTTP 403 / cf-mitigated: challenge`）的数据源展示清晰人话提示与合规处理建议；
  - 「片库与清理」移除重复刮削与四棒飞轮折叠块，统一收纳片源配置、洗版回收站、本地更名落盘与图库瘦身。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 23:12)

> 影响前序版本：① 海报角标（`破解` / `无码` / `流出` / `中字`）升级为深色高对比胶囊，彻底解决亮底海报上标签看不清的问题；② 补齐章节缩略图、剧情分镜抽帧与视觉轻小说 3 条兼容路由（`/api/user/chapters/{id}/thumb/{idx}`、`/frame/{idx}`、`/api/user/story/{id}`），所有已拆解剧情章节卡片与视觉轻小说即时恢复配图与加载；③ 在「管理工作台 → AI 与字幕」补齐完整「全库字幕管理工作台」（缺字幕检索与批量寻字、单部在线挑字、寻字任务进度与队列、全库已存字幕台账、字幕源与验证码）；④ 全站清理前端暴露的技术黑话（去除「自动防 XSS 转义」「SQLite」「JSON」「UDP/mDNS」「Token」「403」「ffmpeg」等研发措辞）。

### Fixed & Upgraded (高对比角标 + 章节缩略图与视觉轻小说修复 + 全库字幕工作台 + 全站人话清净)
- **章节缩略图、分镜帧与视觉轻小说兼容接口 (`server/compat/m35_compat.py`, `server/ai/subtitles.py`)**:
  - 新增 `GET /api/user/chapters/{item_id}/thumb/{idx}` 与 `/frame/{idx}`：本地盘自动缓存 `ffmpeg` 精准时间点截帧，网盘或离线源严格不碰 FUSE、自动降级到去重剧照/横版封面，杜绝黑框缺图；
  - 新增 `GET /api/user/story/{item_id}` 兼容路由并标准化返回 `idx`/`title`/`narration`/`quote`/`thumb`/`frames`（同时重写旧迁移脚本中的遗留 `metadata_id` 路径），修复视觉轻小说无法加载的问题。
- **全库字幕管理工作台 (`apps/web/src/components/admin/SubtitleWorkbenchPanel.tsx`, `apps/web/src/pages/AdminConsolePage.tsx`, `server/ai/subtitles.py`, `server/api/v1/m35_router.py`)**:
  - `health_scan()` 升级为全库精确统计并支持 `q`/`status` 检索，`list_owned()` 支持空 `canonical_key` 返回全库托管字幕台账；
  - 管理工作台「AI 与字幕」页签正式接入完整字幕工作台（全库缺字幕检索/多选批量寻字/单部在线挑字、自动寻字任务进度条与取消、待配队列、已存台账安全移除、字幕源状态与 JavZimu 验证码提交）。
- **海报标签高对比度与全站技术黑话清净 (`apps/web/src/components/media/MarkBadges.tsx`, `apps/web/src/pages/DetailPage.tsx`, `apps/web/src/pages/PlayerPage.tsx`, `apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`, `apps/web/src/components/admin/ScraperCenterPanel.tsx`, `apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`)**:
  - `MarkBadges` 改为 `bg-black/82` 高对比描边胶囊；全站清理「自动防 XSS 转义」「SQLite」「JSON」「UDP/mDNS」「Token」「403」「ffmpeg」等面向用户的不当技术术语，同步更新 `packages/api-schema/openapi-v1.json`（537 路径）与 `tests/test_wave123_backend.py`。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 23:02)

> 影响前序版本：① 修复搬家向导弹窗滚动时外层 `edge-light` 发光边框横切内容的样式 Bug，完整还原 6 大平台身份迁入引导（Amane-Harmony / 原版 Amane / Emby·Jellyfin 本地混用指引 / 本地 NFO·MDCx·JavSP / Jvedio / JavBoss·Stash·其它）与 4 卡人话对账单（彻底移除裸英文表名）；② 彻底修复刮削源健康把数组下标显示成 `0 1 2 3 4 5 6 7` 的 Bug，并将刮削重构为任天堂式「刮削与自动入库中心」（默认透明入库流水 + 展开 4 项专业配置：17 源启停与熔断复位、镜像池编辑与测速、四阶段自动化与网盘定向通知 Webhook、字段优先级与去噪规则）；③ 修复片库「最近入库」排序严格按首次入库时间（`created_at`），不再被后台维护更新旧片顶掉；④ 补齐 `GigaOfficialAdapter` 去横杠/补零候选搜索，并修复整理落盘界面策略预设键（`actor_hierarchy` / `flat_number`）。

### Upgraded & Fixed (6 身份无痛搬家 + 任天堂式刮削中心 + 入库透明流水 + 网盘定向快扫 + GIGA/排序修复)
- **数据搬家抽屉样式修复与 6 大生态迁入完整还原 (`apps/web/src/pages/AdminConsolePage.tsx`, `apps/web/src/components/admin/MigrationWizardPanel.tsx`, `apps/web/src/components/admin/MigrationAndCaretakerPanels.tsx`)**:
  - 外层 `edge-light` 与内层滚动区彻底解耦，修复弹窗滚动边框横切 Bug；
  - 完整呈现 6 大身份卡（`Amane-Harmony`、`原版 Amane`、`Emby / Jellyfin` 含「本地刮削 + Emby 播片」互补指引、`本地目录 / NFO`、`Jvedio`、`JavBoss / Stash / 其它工具`），对账单收口为 4 卡人话汇总 + 全中文可展开明细。
- **任天堂式「刮削与自动入库中心」+ 透明入库流水 + 网盘定向通知 (`apps/web/src/components/admin/ScraperCenterPanel.tsx`, `apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`, `apps/web/src/api/averaV1.ts`, `server/api/v1/m2_router.py`, `server/ingest/pipeline.py`)**:
  - `GET /api/v1/ingest/pipeline/status` 补齐 `outcome`（精准区分 `scraped` / `triage` / `non_standard` / `failed`，不再把刮削未命中标成 `done`）、`scrape_error`、`item_id` 与各盘 `library_monitors`；
  - `GET /api/v1/scraper/sources/health` 返回按源聚合的 `sources_meta` 与 `field_priority`，新增 `PUT /api/v1/scraper/sources/{source_id}` 启停热更新与 `PUT /api/v1/scraper/field-priority`；
  - 前端默认呈现透明 4 步入库流水、各盘防风控状态与单号试刮，展开「高级刮削配置」提供 17 源启停/熔断复位、镜像池自定义与测速、刮削专用代理、四阶段自动化与网盘 Webhook/子目录秒扫、字段优先级与去噪规则；整理落盘面板新增模板与落盘模式选择器并修正 `actor_hierarchy` / `flat_number` 预设键。
- **最近入库排序与 GIGA 番号候选增强 (`server/domains/query_builder.py`, `server/scraper/adapters.py`, `server/scraper/field_registry.py`)**:
  - `CORE_SORTS["recent"]` 改为 `m.created_at DESC` 防止后台维护刷新旧片顶掉刚入库新片；`GigaOfficialAdapter` 增加去横杠与 3 位补零候选（覆盖 `SPSG-06` 等编号），同步补全 `field_registry.py` GIGA 前缀并更新 `packages/api-schema/openapi-v1.json`（534 路径）及 `tests/test_wave123_backend.py`。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 22:40)

> 影响前序版本：① 影片详情页「主演」升级为带圆形头像与拍摄年龄（`XX岁`）的可点名片，点进直接跳转演员详情页；下方「同系列作品」标题与「同番号前缀作品 / 同片商作品」彻底解耦；② 修复点击导演后筛选失效返回全库的 Bug；③ 补齐 `/api/user/chapters/{id}` 与 `/api/user/chapters/analyze` 兼容路由，已迁移的 10,166 部 AI 剧情章节立即可见；④ 旧版数据迁移补齐漏搬的 `translations.db`（`translations` 表）、`user_tags` / `metadata_user_tags`、维度与演员 `is_favorite` 及 `img_dims` / `name_pinyin`；⑤ 管理工作台正式移植旧网页打磨好的多平台无痛搬家向导（Amane 断点进度条 + Emby 精准挑库 + Jvedio 上传 + 图库瘦身）与「自动入库与刮削状态」工作卡（放回「片库与清理」主视线内，含集群批量待确认、试刮与镜像测速）。

### Fixed & Upgraded (详情页导演/主演头像年龄/章节修复 + 全量旧库漏项补搬 + 新网页搬家与刮削就位)
- **导演/发行商维度筛选修复 (`server/domains/query_builder.py`)**:
  - `query_browse()` 补齐 `facet_kind == "director"`（兼容多导演 `/` `,` `、` 拆分匹配）与 `"publisher"` 过滤及 `override_keys_for()` 支持，彻底消除从详情页点进导演返回全库 14,947 部的问题。
- **详情页演员头像 + 拍摄年龄 + 剧情章节兼容路由修复 (`server/compat/router.py`, `server/compat/m35_compat.py`, `apps/web/src/pages/DetailPage.tsx`, `apps/web/src/types/amane.ts`)**:
  - `GET /api/user/item/{id}` 附带 `actor_details`（复用 `get_item_cast()` 自动计算发行日出演年龄与签名头像）及 `has_chapters`/`chapter_count`/`has_story`；
  - `server/compat/m35_compat.py` 补齐缺失的 `GET /api/user/chapters/{item_id}` 与 `POST /api/user/chapters/analyze`（此前全员 404 导致已迁移章节显示为空且手动拆解失败），并返回明确人话状态/报错；
  - `DetailPage` 渲染主演头像+年龄标签、拆分「同系列作品」标题（不再与同番号前缀/同厂牌混称）、透传真实拆解错误提示。
- **旧版 Amane 迁移全表审计与 4 项漏搬修补 (`server/db/migrate_v3.py`, `server/providers/legacy_amane.py`)**:
  - `translations.db` 兼容读取 `translations` 表（原仅查 `backfill` 表导致漏掉 17,674 条中文翻译缓存）；
  - `LegacyAmaneProvider` 同步合并旧库 `user_tags` / `metadata_user_tags`（924 条用户自定义标签）；
  - `migrate_v3.py` 同步迁入旧库 `directors/studios/series/tags/publishers/actors.is_favorite` 收藏与 `user.db` 的 `img_dims`/`name_pinyin` 性能缓存。
- **旧网页打磨好的搬家与刮削正式就位新版工作台 (`apps/web/src/components/admin/MigrationAndCaretakerPanels.tsx`, `apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`, `apps/web/src/pages/AdminConsolePage.tsx`, `apps/web/src/api/averaV1.ts`)**:
  - 搬家抽屉升级为多平台只读搬家向导（Amane 后台刷新不断线进度条/暂停/断点续传/边搬边瘦身 + Emby/Jellyfin 精准挑库 + Jvedio `.sqlite` 上传 + 图库无损瘦身进度卡）；
  - 「片库与清理」主视线内新增「自动入库与刮削状态」工作卡（实时任务队列进度 + 集群批量待确认/一键清花絮 + 单号试刮 + 镜像池测速切源 + 图库瘦身），补齐回归单测 `tests/test_wave123_backend.py` 与 `packages/api-schema/openapi-v1.json`（532 路径）。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 22:26)

> 影响前序版本：① 文件夹次级配置卡新增可编辑的「文件夹路径」输入框与「浏览选择路径」下拉，并探测显示 Docker 容器层真实只读挂载状态（`mount_read_only`）；② 洗版移入回收站精准区分「应用内只读保护」与「Docker 容器 `:ro` 只读挂载」并展示清晰人话提示与解法。

### Fixed & Upgraded (文件夹路径可编辑 + 容器 `:ro` 挂载真实探测与人话提示)
- **真实挂载只读探测 (`server/providers/fs_probe.py`, `server/api/v1/router.py`, `server/scraper/quality.py`)**:
  - 新增零磁盘 I/O 的 `is_mount_read_only()`（Linux 下直接读 `/proc/mounts`），`GET /api/v1/libraries` 返回 `mount_read_only`；`QualityVersionManager.move_to_recycle_bin()` 精准区分应用内 `LIBRARY_READ_ONLY_GUARD` 与容器级 `MEDIA_VOLUME_READ_ONLY (:ro)`。
- **文件夹次级卡片补齐修改路径与容器只读警示 (`apps/web/src/components/admin/CategorySourceConfigPanel.tsx`, `apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`, `apps/web/src/api/averaV1.ts`)**:
  - 次级配置卡新增「文件夹路径」编辑与内联挂载目录浏览选择；若检测到容器 `:ro` 挂载则直接醒目提示解除方式；洗版页透传后端精确 `reason_human` 并明确标注 `容器只读(:ro)` / `只读保护` / `网盘`。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 22:18)

### Upgraded & Fixed (8 大类拆分 + 首页独立封面与双视图 + 详情页去重与同番号前缀 + 本地/网盘备份归档插件)
- **片源配置 8 大类细化 (`apps/web/src/components/admin/CategorySourceConfigPanel.tsx`)**:
  - 拆分为 `日本影片（JAV）`、`FC2`、`国产自拍 / 网黄`、`国产厂牌（麻豆 / 糖心等）`、`欧美影片`、`里番动漫`、`AI 漫剧 / 3D`、`小视频 / 其他混合`（外加插件自定义大类），优化目录归属推断。
- **首页独立真封面 + 新/旧双视图切换 (`server/compat/router.py`, `apps/web/src/pages/HomePage.tsx`, `apps/web/src/types/amane.ts`)**:
  - `/api/user/home` 为每个 `libraries` 条目与每个非空 `content_categories` 大类独立选取去重真封面（杜绝全员共用首张推荐图）；前端 `HomePage` 新增持久化「大类与分组 / 经典文件夹」双模式切换。
- **详情页去重与同番号前缀补齐 (`server/domains/discovery.py`, `apps/web/src/pages/DetailPage.tsx`, `server/ai/llm_core.py`)**:
  - `get_item_facets()` 新增 `prefix_block`（含部数与预览海报）与单对象 `director`（含部数与预览海报）；`DetailPage` 移除头图重复字段、在「演职员与归属」补齐可点番号前缀，下方关联探索卡补齐「同番号前缀作品」且仅展示 `count >= 2` 有效合集；多模态槽位明确标注当前不消耗云端 API。
- **洗版插件钩子与「本地+网盘备份归档管家」插件 (`server/plugins/manager.py`, `server/scraper/quality.py`, `server/api/v1/m2_router.py`, `server/context.py`, `plugins-examples/local_cloud_archive/{manifest.json,plugin.py}`, `apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`)**:
  - `PluginManager` 新增故障隔离 `register_wash_filter` / `apply_wash_filters` 钩子并挂载到 `QualityVersionManager`；洗版接口新增 `is_cross_storage_backup`、`plugin_protected_count` 与 `?include_protected=true`；
  - 落地真实可配置插件 `local_cloud_archive`（默认启用，可在管理台配置开关与归档目录，支持详情页一键归档/取消归档与洗版自动豁免），补齐端到端单测 `tests/test_wave123_backend.py`。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 22:02)

### Fixed & Integrated (默认模型顶栏切换 + 切页置顶 + 详情页导演/系列补全 + 图片本地化合入)
- **LLM 顶栏快捷切换默认模型 (`apps/web/src/pages/AdminConsolePage.tsx`)**:
  - 顶栏状态卡直接接入 `cfg.profiles` 多模型方案池（兼容回退旧表 `profiles`），一键选择即更新 `default_profile_id` 切换默认模型。
- **切页自动置顶且保留后退滚动 (`apps/web/src/components/layout/AppShell.tsx`)**:
  - 在 `useLayoutEffect` 中监听路由 `pathname` 变化，凡非 `POP`（前进/切标签）导航即在虚拟列表测量前将窗口滚动归零，彻底消除切到片库从中间开始的现象。
- **详情页导演/系列/发行商修复 + 旧库复数导演迁入 (`server/compat/router.py`, `server/providers/legacy_amane.py`, `apps/web/src/pages/DetailPage.tsx`, `apps/web/src/types/amane.ts`)**:
  - `_item_card()` 补齐 `director` 与 `publisher` 字段输出；`LegacyAmaneProvider.import_catalog()` 补齐读取旧库 `metadata.directors`（JSON 数组）与 `metadata_directors`/`directors` 关联表；`DetailPage` 头图信息行与右侧「演职员与归属」卡完整呈现并支持一键跳转同系列/同导演/同制作商；
  - 整合验证 `05736fa`（`server/media/poster_localizer.py`、`tests/test_poster_localizer.py`）并导出 `packages/api-schema/openapi-v1.json`（530 路径）；补齐回归单测 `tests/test_wave123_backend.py`。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 21:55)

### Upgraded & Fixed (按大类反转片源配置 + 极简分组体验 + 洗版尾号分集保护与批量操作 + 视觉查重证据 + 全站返回状态同步)
- **按大类归口添加文件夹（4204baf）(`apps/web/src/components/admin/CategorySourceConfigPanel.tsx`, `server/api/v1/router.py`)**:
  - 新增 `CategorySourceConfigPanel`：顶部仅留「只需把文件夹添加到对应大类，其余全部自动完成」，平铺 5 大内置大类及插件扩展大类，接入 `/api/v1/libraries/browse-mounts` 浏览下拉一键勾选添加；点击已添加胶囊展开次级配置卡片（`PUT /api/v1/libraries/{key}` 新增 `writeback_enabled` 支持，兼容只读/网盘/扫描间隔/安全移除）；底部轻入口收纳 `接入 Emby / Jellyfin` 与 `从旧版 Amane / Jvedio 搬家`。
- **极简「分组」体验与目录展开文案修正 (`apps/web/src/pages/LibraryPage.tsx`, `apps/web/src/pages/HomePage.tsx`)**:
  - 移除首页长文案分组引导卡与「物理媒体库（按文件夹）」工程括号词；片库顶部自动排好大类 + `未看 4K` / `最近入库` + 已保存分组 + `+ 新建`；筛选条末尾「保存为分组」弹窗仅留名称、`显示在首页`、`设为私密` 3 项 + `POST /api/v1/groups/preview` 实时命中数；目录总数 `<= 9` 直接全显，超过时显示「还有 +N 个」。
- **洗版尾号分集保护、同级重复识别与批量清理 (`server/scraper/quality.py`, `server/api/v1/m2_router.py`, `apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`)**:
  - 新增 `_assign_sibling_trailing_parts()` 保护同前缀 `-1/-2/-3` / `_1/_2` / `-A/-B` 分集，同时保留 Windows 重复副本 `foo (1).mp4` 与同级重复破解版（`wash_reason = duplicate_same_tier`）检出；
  - 新增 `POST /api/v1/quality/recycle-batch` 与带筛选参数的 `GET /api/v1/quality/redundant/export`；前端洗版区新增 5 档分类筛选、目录过滤、搜索、20 组/页分页、多选批量移入回收站与按筛选/已选导出清单。
- **视觉查重说服力证据与全站返回状态同步 (`server/media/vhash.py`, `apps/web/src/components/media/CreatorWallView.tsx`, `apps/web/src/pages/{LibraryPage,DiscoverPage,MinePage,FacetsPage}.tsx`)**:
  - `list_candidates()` 新增 `preview_timestamps`、`duration_diff_sec`、`watermark_penalty` 与 `evidence_summary`；查重卡片展示全部 4 帧带时间戳、时长、大小、匹配原因，并按 `recommended_keep` 动态高亮推荐保留按钮；
  - 将 `creator` / `unassigned` / `dedup` / `view` / `ch` / `tag` / `sub` / `kind` 全量同步到 URL `searchParams`，彻底解决点击影片详情返回后多退一级的问题；同步导出 `packages/api-schema/openapi-v1.json`（529 路径）并补齐回归单测 `tests/test_wave123_backend.py`。

### Previous Batch (`0.3.5-m3.5.1`, 2026-12-12 21:14)

### Fixed & Upgraded (洗版安全防误删 + 回收站人话清空 + 排序持久化 + 未归属散片 + 欧美演员/厂牌拆分 + LLM 实时拉取最新模型)
- **洗版引擎安全加固与回收站清空 (`server/scraper/quality.py`, `server/api/v1/m2_router.py`, `apps/web/src/components/admin/ScraperQualityOrganizerPanels.tsx`)**:
  - `scan_redundant_versions()` 按 `_extract_part_or_scene_key()` 分桶，杜绝 `scene_1..5` / `part_1..N` / `ep1..N` 互相洗版；过滤不在 `libraries` 或非真实路径的幽灵 `0 B` 源，并自动为实盘 `file_size=0` 文件补回真实大小；
  - 新增 `DELETE /api/v1/quality/recycle-bin/{id}` 与 `POST /api/v1/quality/recycle-bin/purge`，前端洗版页清晰展示暂存件数与占用空间，支持还原与彻底清空。
- **LLM 实时拉取最新模型列表 (`server/ai/llm_core.py`, `server/api/v1/m3_router.py`, `apps/web/src/design/llmPresets.ts`, `apps/web/src/pages/AdminConsolePage.tsx`)**:
  - 新增 `POST /api/v1/ai/llm/models` 调用 `{base_url}/models` 实时拉取对话模型（自动过滤 `embedding`/`tts`/`imagen` 并按高版本与 `-latest` 置顶排序）；Gemini 预设切至 `gemini-flash-latest` / `gemini-pro-latest` / `gemini-3.5-*`，前端支持一键「拉取最新模型」并在「测试连通」后自动刷新下拉列表。
- **排序记忆 + 国产散片入口 + 欧美演员/厂牌拆分 + `4204baf` 极简文案 (`server/domains/creators.py`, `server/api/v1/creators_router.py`, `apps/web/src/{pages/LibraryPage.tsx,pages/HomePage.tsx,components/media/CreatorWallView.tsx,api/averaV1.ts}`)**:
  - `LibraryPage` 与 `CreatorWallView` 持久化 `sort` / `order` / `layout` 至 `localStorage`；
  - 新增 `GET /api/v1/creators/unassigned`、`POST /api/v1/creators/{id}/claim-item` 与 `GET /api/v1/creators/studios`，落地网黄墙「未归属散片」独立入口及欧美「全部影片 | 按演员 | 按厂牌」三分离视角；精简首页分组提示至克制一行；同步导出 `packages/api-schema/openapi-v1.json`（528 路径）。

### Upgraded & Fixed (大类原生主视图 + 严格按大类过滤目录 + 首页智能分组高亮引导 + Gemini 404 精准诊断)
- **按大类严格过滤目录 & 系列折叠回传 (`server/compat/router.py`, `apps/web/src/types/amane.ts`, `apps/web/src/api/client.ts`)**:
  - `_list_libraries_with_counts()` 增加 `content_type_counts`（按归一化大类统计各目录实有部数），`/api/user/browse?series_collapse=1` 透传 `series_episode_count` / `series_watched_count`。
- **大类原生默认主视图 (`apps/web/src/components/media/CreatorWallView.tsx`, `apps/web/src/pages/LibraryPage.tsx`, `apps/web/src/api/averaV1.ts`)**:
  - 新增 `CreatorWallView`：支持圆形头像网黄/创作者卡片墙、原地点击下钻浏览单人作品与重裁头像/移出作品、折叠待归集一键建卡与内嵌视觉查重对比合并抽屉；
  - `LibraryPage` 移除错误的 `/actors` 跳转，改为：`国产自拍/网黄` 默认「按网黄」视图（可切「全部视频」）、`里番/3D漫剧` 默认「按系列折叠」（卡片显示 `共 N 集` 徽章，可切「全部单集」）、`欧美` 支持切「按演员/厂牌」，且「存为分组」为管理员直连 `POST /api/v1/groups` 落盘首页智能分组。
- **首页「智能分组」高亮引导 + Emby 兼容默认 (`apps/web/src/pages/HomePage.tsx`)**:
  - 尚无分组时在物理媒体库上方呈现可关闭液态玻璃高亮引导卡（支持「✨ 一键生成推荐分组」或跳片库自建）；已有分组时置顶展示「智能分组」卡片墙并允许一键折叠/展开下方物理目录。
- **Gemini/OpenAI 连通测试加固 (`server/ai/llm_core.py`, `apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`)**:
  - 跳过对 Google Gemini / OpenAI / OpenRouter 注入 DeepSeek 专属 `thinking` 字段；`test_profile()` 解析并脱敏显示 Google/OpenAI 错误详情，遇 404 时自动探测 `/models` 列出可用模型示例；统一清理「测试草稿」文案为「测试连通」。

### Fixed (孤儿拆解记录过滤 + `AMATEUR` 归入 JAV + LLM 表单去重统一)
- `server/ai/subtitles.py` (`list_analyzed_films`): 始终跳过不在 `catalog_items` 中的孤儿 `canonical_key`，杜绝无封面 `LEGACY-ID-*` 浮至列表首页；`server/db/migrate_v3.py` (`migrate_user_db_incremental`) 无条件保留 `amane.db` 真实归一化番号以便未来入库自动挂载；
- `server/media/classifier.py` (`alias_map`): 补齐 `"amateur": "jav"`，将旧版 `AMATEUR` 日系素人番号统一归并至 `JAV`；
- `apps/web/src/{pages/AdminConsolePage.tsx,components/admin/PluginsMcpBackupPanels.tsx}`: 将「模型设置」与「多模型方案池」合并为唯一顶层表单，提供模型下拉选择、一键测通与「保存为默认模型 / 仅加入方案池」，下方仅保留紧凑已保存方案条（支持测通/编辑回填/设为默认/删除）与折叠式 6 场景功能路由；补齐回归单测 `tests/test_wave123_backend.py`。

### Upgraded & Fixed (旧库 `amane-user-dev` 全量拆表无损迁入 + 大类分空间媒体库重构 + LLM 多模型按功能独立路由)
- **旧版 `amane-user-dev` 拆表迁移全量适配 (`server/db/migrate_v3.py`, `tests/test_wave123_backend.py`)**:
  - 支持 `media_plot_meta`（`status='done'` → `'ok'`）+ 按章分行的 `media_chapters` 自动聚合迁移；
  - 支持 `plot_tags.count`、`plot_tag_aliases.canonical`、`media_plot_tags(metadata_id, tag_id)` 按 ID 反查标签名；
  - 支持 `story_scripts_v2` 视觉轻小说、富字段 `still_attrs`（同步迁出 `sem_vec_blob`/`vec_blob` 至 `still_embeddings`）、无 `slug` 的 `visual_channels`（自动跳过隐藏项），以及 `subtitle_item`/`subtitle_owned`/`subtitle_version` 按 `item_id` 映射，新增幂等无损增量接口 `migrate_user_db_incremental()`。
- **按内容大类分空间管理、AI 白名单与媒体库前端重做 (`server/compat/router.py`, `server/domains/query_builder.py`, `server/ai/subtitles.py`, `server/api/v1/m3_router.py`, `server/ingest/pipeline.py`, `server/caretaker/service.py`, `apps/web/src/{pages/LibraryPage.tsx,components/media/ContentChannels.tsx,components/discover/DiscoverParityPanels.tsx,api/client.ts,api/averaV1.ts,types/amane.ts}`)**:
  - `GET /api/user/config` 返回按多用户权限过滤的实时 `content_types` 计数，并为同名媒体库自动生成安全 `disambiguator`（`本地` / `网盘` / `Emby`，不暴露宿主机路径）；
  - React 媒体库页彻底消除「24 颗同类灰胶囊混排」，落地「大类频道切换条（自动适配当前大类特征、隐藏无关日系项并给国产自拍提供创作者/视觉查重快捷入口）+ 搜索与排序下拉分离 + 有左标签可折叠目录/特征行 + 色彩情绪移入高级抽屉 + 仅在有筛选时出现的已选条件条」；
  - 「已用 AI 拆解的影片」补齐服务端 `q` / `story_only` / `content_type` 筛选与前端大类胶囊和分页，支持流畅浏览万部级拆解库。
- **LLM 多模型方案池与 6 场景按功能独立路由 (`server/ai/llm_core.py`, `server/api/v1/{m2_router,m3_router}.py`, `server/compat/m35_compat.py`, `apps/web/src/components/admin/PluginsMcpBackupPanels.tsx`)**:
  - `LLMCore` 扩展 `profiles` / `default_profile_id` / `task_routes` 与 6 大功能槽位（`search`、`translate`、`plot_split`、`story`、`creator_norm`、`vision`），按任务自动选择对应模型端点、密钥与单价计费，同时保持 7 道安全熔断与双池日限额；
  - 新增 `POST /api/v1/ai/llm/test-profile` 单方案连通测试（密钥脱敏且重保存不丢失），Web 控制台新增折叠式「高级设置：多模型方案与按功能独立指派」面板；同步导出 `packages/api-schema/openapi-v1.json`（521 条路径）。

### Hardened & Fixed (`gpt-6.3-astra` 增量代码巡检 R1–R10 全清零)
- **R1 / R7 / R8 / R9 非 JAV 后台自动刮削巡检修复与加固 (`server/domains/creator_enrichment.py`, `server/scraper/{stashbox,tpdb,anime_dlsite}.py`, `server/app.py`)**:
  - **R1**：修复 `run_pending_non_jav_sweep()` 误读 `clients["bangumi"]`（实际键为 `"bgm"`）导致自动补刮静默抛出 `KeyError` 的 P0 缺陷；
  - **R7**：改为按 `id < cursor` 游标分批扫描，避免前 48 部进入冷却后饿死更早入库的存量影片；
  - **R8**：`StashBoxClient` / `ThePornDBClient` / `BangumiClient` / `DLsiteClient` 区分网络错误与真实未命中；网络不可用时改为 10 分钟短重试并在连续 3 次网络故障时自动熔断中止本轮，不再误判为 24h 冷却；
  - **R9**：统一后台单飞锁并接入 FastAPI lifespan 优雅停机等待（`stop_background_sweep` / `resume_sweeps`）。
- **R2 / R3 多用户分库隔离与片源路径收口 (`server/api/v1/{creators_router,router}.py`, `server/domains/creators.py`, `server/compat/router.py`, `server/providers/base.py`, `apps/web/src/{pages/DetailPage.tsx,adapters/sourceDisplay.js,types/amane.ts}`, `apps/legacy-dev/app.js`)**:
  - **R2**：创作者列表、创作者详情与待归集建议全链路接入 `resolve_allowed_library_keys()`，过滤未授权库作品、封面签名与重复计数；
  - **R3**：`get_catalog_item()` 与兼容详情接口按角色分级序列化片源，viewer 走白名单字段仅返安全 `filename`，admin 保留完整诊断路径与复制按钮，React 详情页与 `/legacy-dev` 同步适配。
- **R4 / R5 / R6 / R10 兼容性、代理路由、网盘防护与国产解析加固 (`server/media/{cn_parser,vhash}.py`, `server/config.py`, `server/**` HTTP 客户端)**:
  - **R4**：消除 `cn_parser.py` Python 3.12 专属 f-string 反斜杠语法，恢复 Python 3.11 AST 完整兼容；
  - **R5**：`ProxyRouter.resolve()` 按协议区分 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY` 并严格遵守 `NO_PROXY`（域名后缀、端口、IP/CIDR、`*`），全仓使用 `ProxyRouter` 的 `httpx.Client` 显式加 `trust_env=False` 防止绕过 `local_direct` 与 `NO_PROXY`；
  - **R6**：`vhash.py` 接入 `get_cloud_mount_scope` + `is_path_on_cloud_mount` 拦截嵌套挂载于网盘目录下的路径，零误碰网盘；
  - **R10**：`cn_parser.py` 在剥离广告域名前优先提取国产厂牌编号（如 `MD-0234-fulibl.net-Title.mp4`），避免编号被连字符域名正则吞掉；新增 32 项专项回归测试 `tests/test_astra_review_r1_r10.py`。

### Fixed & Upgraded (非 JAV 自动刮削闭环 + 高精度待归集引擎 + 影片详情排查面板 + 欧美/国产统一规范展示)
- **非 JAV 自动在线刮削全链路打通 (`server/ingest/pipeline.py`, `server/context.py`, `server/caretaker/service.py`, `server/domains/creator_enrichment.py`, `server/api/v1/creators_router.py`)**:
  - `pipeline.py` Stage 1 将 `is_non_jav_direct` 判定前置至 `is_ns` 之前，确保欧美/里番/3D/国产自拍新片入库即自动走 `enrich_item_non_jav` 而不再落入 JAV 脏文件名分诊；
  - `caretaker` 注入 `creator_enrichment`，在 `metadata_enrich` 中新增带 24h 冷却的 `run_pending_non_jav_sweep()` 后台定时补齐；`PUT /metadata/providers` 保存密钥或 `POST /metadata/providers/test` 测通后自动单飞唤醒后台补刮。
- **高精度创作者发现与中文清洗 (`server/domains/creators.py`, `server/media/cn_parser.py`)**:
  - `suggest_unclaimed_creators()` 升级为繁简归一 + 营销/TLD 硬拒 + 五类高置信结构位提取（`@handle` / `『...』` / 干净短目录 / 短括号 / 跨文件前缀）+ ≥80% 重叠集合坍缩（单广告目录产 0 张垃圾卡）；
  - `cn_parser.py` 禁用 `com`/`net` 等 TLD 误认创作者，修复残缺 `】` 括号，识别 `『 劉 玥 』`/`七天探花`/`小七小天探花`/`小飞探花`/`YuzuKitty`，并自动抽取 `21. 12.15` 类短日期至 `release_date` 剥离干净标题。
- **详情排查信息与欧美/国产三段式卡片统一展示 (`server/api/v1/router.py`, `apps/web/{index.html,app.js,styles.css}`, `tests/test_catalog_creator_ux_overhaul.py`)**:
  - `GET /api/v1/catalog/items/{ck}` 片源关联返回 `library_name` 与 `is_cloud_mount`，详情弹窗重构为带中文库名、在线状态、文件大小、完整路径与「📋 复制路径」的排查卡片，彻底消除 `lib-6` / `Tier0=complete | Tier1()` / `legacy_amane` 工程黑话并补裂图兜底；
  - `renderFilmCard()` 统一欧美（`厂牌 · 日期`）、国产厂牌（`编号 · 厂牌`）、国产自拍（`创作者 · 日期`）三段式规范展示，标题去重不杂乱。

### Fixed & Upgraded (视觉去重自动化与创作者直达 + 代理诊断与环境代理兜底 + 扫描截断显式告警)
- **视觉指纹自动入库与创作者页直达去重 (`server/media/vhash.py`, `server/ingest/pipeline.py`, `server/context.py`, `apps/web/{index.html,app.js}`)**:
  - `vhash.py` 将 `cn_studio` 纳入 `_DEFAULT_DEDUP_CTYPES` 并新增 `index_single_item()`；`AutoIngestPipeline` 第 2 棒为本地物理盘非 JAV 新片自动计算视觉指纹（严禁触碰网盘/STRM）；
  - 创作者卡片新增 `🔁N重复` 角标，创作者工具栏与创作者详情弹窗新增一键「🔍 视觉查重 / TA 的作品查重」按钮直达 4 帧并排对比合并工作台；扫库若被单次上限截断（`truncated=true`），明确提示用户继续扫描或放开上限。
- **代理环境兜底与旁路由规则漏配精准诊断 (`server/config.py`, `server/domains/creator_enrichment.py`)**:
  - `ProxyRouter.resolve()` 在 `scraper_proxy` 留空时自动兜底读取容器环境代理变量；`test_provider()` 遇到 TLS EOF 时精准提示检查旁路由是否漏加 `stashdb.org` / `api.theporndb.net` 规则或在应用内填写代理。

### Upgraded (片库交互与创作者管理台全面打磨 + 创作者分类去 JAV 与网黄/推特统一)
- **创作者分类收敛与体验补齐 (`server/domains/creators.py`, `server/media/western_parser.py`, `apps/web/{index.html,app.js,styles.css}`, `tests/test_catalog_creator_ux_overhaul.py`)**:
  - `list_creators()` 返回按产品分类归并的实时 `kind_counts`（排除 `jav_actor`），并将 `cn_selfie` 与 `twitter_creator` 统一归入同一「网黄 / 自拍」池；
  - Web「按创作者」默认切为 `creator_kind=creators`（彻底移除 `日本演员` 胶囊，批量归入与合并重复下拉同样排除 JAV 女优），分类胶囊展示实时人数并对 0 人分类视觉弱化；创作者详情支持原地修改并锁定分类；点「看作品 / 只看 TA 的作品」自动清理残留互斥筛选；
  - `western_parser.py` 补齐空格分隔欧美厂牌名拦截（如 `Backroom Casting Couch`），杜绝厂牌名混入欧美演员列表。
- **后端清洗、冷启动降噪与批量管理接口 (`server/media/cn_parser.py`, `server/domains/{creators,query_builder,smart_groups}.py`, `server/api/v1/{creators_router,router}.py`, `tests/test_catalog_creator_ux_overhaul.py`)**:
  - `cn_parser.py` 扩展清洗国产搬运裸域名前缀（如 `guochan2048.com-`）、圆括号域名（如 `（x1080x.com）`），并将创作者目录下的 `fulibl.net (103)` 等纯域名序号文件解析为 `LoveLolita #103`；
  - `creators.py` 扩充英文与成人通用词停用表、禁止对欧美自由场景标题分词聚类、过滤 `creator_blocklist` 与库根目录名；新增 `POST /api/v1/creators/dismiss-suggestion` 一键拉黑误建议、`DELETE /api/v1/creators/{id}/works/{item_id}` 单部作品移出档案、以及 `GET /api/v1/creators` 排序与 `western_performer/western_star` 兼容筛选；
  - `router.py` 新增 `POST /api/v1/catalog/items/batch`（管理员权限），支持多选影片一键归入创作者、批量改大类并锁定、批量加入片单或分组；同步 OpenAPI 至 513 条路径。
- **片库页与创作者工作台完整交互重做 (`apps/web/{index.html,app.js,styles.css}`)**:
  - 精准化分组入口说明（副标题与保存弹窗同步说明分组将显示在首页），同名目录芯片自动拼接路径父段区分并支持悬停看全路径；
  - 「按影片」补齐 8 项排序、真实页码与每页条数分页、可折叠筛选栏（折叠时展示激活条件数）、非 JAV 卡片标题去重（不再上下重复显示长文件名）与管理员「批量整理模式」；
  - 「按创作者」切换时自动隐藏影片专属控件并换上创作者类型胶囊、排序、分页与紧凑可忽略待归集条；创作者详情弹窗加宽至 860px、彻底清除 `local_parser` / `(cn_selfie)` 等内部工程词、编辑/合并默认折叠按需展开、主体直接展示带缩略图/时长/一键移出按钮的作品网格，头像区直达「📷 重裁头像」。

### Hardened & Optimized (`gpt-6.3-astra` 第一性原理深度巡检 12 项实锤优化全清零)
- **多用户分库权限与上游凭据安全 (`server/api/v1/{router,m3_router,m35_router,creators_router}.py`, `server/compat/m35_compat.py`, `server/domains/discovery.py`)**:
  - **F1**：`v1_streams()` 补传 `allowed_library_keys`、`stream-choice` 补 `assert_item_allowed`、GIF 导出在 `source_id` 与自动选源双分支强制按分库权限过滤；
  - **F2**：远端 Emby/Jellyfin 播片替换为 `_RemotePlayback` ASGI 流代理，强制校验上游同源且 `follow_redirects=False`，凭据仅放 `X-Emby-Token` 头，彻底消除 302 外泄 `api_key`；
  - **F4 & F5**：`GET /api/v1/dedup/candidates` 改为 `require_admin`；`get_item_similar` 与 `get_item_siblings`（原生与兼容双路由）全部接入 `assert_item_allowed` 与 `catalog_sources` 分库 `EXISTS` 过滤，并用 SQL 预筛+轻量列读取替代全表 `SELECT *`。
- **数据安全、跨库一致性与网盘防风控 (`server/domains/{creator_enrichment,local_metadata}.py`, `server/db/{schema,connection}.py`, `server/providers/{base,local_dir}.py`, `server/media/media_optimizer.py`)**:
  - **F3**：追踪 `match_provenance`（`fingerprint` / `text_corroborated` / `text_ambiguous`），引入 `_corroborates_scene()` 校验唯一独立交叉印证信号，杜绝模糊文本命中触发毁灭性自动合并；
  - **F6**：在 `catalog.db` 新增 `pending_key_migrations` 崩溃恢复日志表并在 `init_and_migrate()` 自动重放；`rekey_local_item` 与自动合并先在 `catalog.db` 事务内迁移 `smart_groups` / `catalog_comments` / `scrape_raw_cache` 并记日志，提交后再幂等迁移 `user.db`，杜绝目录失败留孤儿历史；
  - **F7 & F8**：云盘分批截断扫描不再把已跳过存量计入 `effective_limit` 且仅持久化完全扫完目录的 `mtime`，防止剩余文件被永久跳过；`media_optimizer.py` 启动前加载 `cloud_roots` 跳过全部云盘路径 `is_file()` 探测，并将全部文件探查移出 SQLite 写锁、改为短事务分批提交。
- **万级大库性能消除 O(N²) 与 ReDoS (`server/media/{western_parser,vhash}.py`, `server/providers/local_dir.py`, `server/domains/{creators,local_metadata}.py`, `tests/test_astra_63_optimizations.py`)**:
  - **F9**：修复 `western_parser.py` 嵌套数字重复导致的指数级回溯（线性 `\d[\d _-]*`）；
  - **F10 & F11**：`local_dir.py` 源文件查询补齐 `(provider, library_key, file_path, external_id)` 命中唯一索引并复用单次查询；`creators.py` & `local_metadata.py` 引入批次级 `CreatorMatchIndex` 缓存，消除每文件全表扫 `actors`；
  - **F12**：`vhash.py:scan_duplicates()` 改为「短读事务 → 纯内存一次预解码 + 时长滑动窗口/关键帧分桶 LSH 候选剪枝（1,000 条指纹候选对缩减 94.1%） → 短分批写事务」，彻底释放比对期间数据库写锁；新增 `tests/test_astra_63_optimizations.py` 17 条回归用例，全量 `pytest` 213/213 通过。

### Added & Fixed (国产与欧美离线+在线双层结构化元数据引擎 + 存量一键无损重解析)
- **欧美结构化解析引擎 (`server/media/western_parser.py`, `server/media/metadata_common.py`)**：原生支持场景点分命名（`Deeper.23.03.09.Nicole.Doshi...`）、方括号厂牌（`[PrimalFetish]` / `[Blacked]`）、双横线 `@Studio`（`Rebecca Volpetti -- @PornWorld -- ...`）、横线分段（`BackRoomCastingCouch - Veronica - ...` / `Avery Cristy - The View Ep 4`）及演员子目录继承（`.../Rebel Rhyder/rebel1080.mp4`），内置 ~80 个主流欧美厂牌规范词典、英文日期解析与编码垃圾词清洗。
- **国产自拍/网黄/厂牌结构化解析引擎 (`server/media/cn_parser.py`, `server/media/classifier.py`)**：自动识别文件夹与括号创作者别名（如 `【HongKongDoll】玩偶姐姐`、`Onlyfans-nana_taipei-Collection`、`~Mr.rich~`、`探花郎李寻欢`）、自动降噪垃圾文件名回退父目录标题、自动识别国产厂牌编号并关联 `cn_studios_seed.json`，全英文短标签升级为严格词边界正则杜绝 `OL` 误伤。
- **扫库/补全/存量重解析全链路打通 (`server/domains/local_metadata.py`, `server/providers/local_dir.py`, `server/domains/{creator_enrichment,creators,query_builder,smart_groups}.py`, `server/api/v1/{creators_router,groups_router}.py`, `tests/test_cn_western_metadata_engine.py`)**：扫库与 `enrich_item_non_jav()` 均先以离线结构化解析打底并自动建/关联创作者与演员档案，配好代理后自动在线升级且严守人工锁定；新增 `POST /api/v1/creators/reparse-non-jav`（并接入 `auto-bootstrap`）支持对存量国产/欧美库一键无损修复假番号、清误标签、补齐演员/厂牌/创作者并同步重建 FTS；优化直连 TLS EOF 报错提示并同步 OpenAPI 至 510 条路径。

### Hardened & Fixed (架构师 + Codex CLI 第一性原理全仓会诊 18 项深水缺陷清零)
- **数据库底座、FTS 索引身份与高并发稳定性 (`server/db/{connection,canonical_merge}.py`, `server/providers/{base,local_dir}.py`, `server/scraper/translator.py`, `server/app.py`, `server/mcp/router.py`)**:
  - 消除每次请求重复执行 `PRAGMA journal_mode=WAL` 的锁抖动，统一配置 16MB 页缓存与内存临时表，补齐启动期 `CATALOG_SCHEMA_V5_COLUMNS` 防御校验；
  - 彻底修复 `catalog_fts` 无显式 `rowid` 导致的 `rowid != catalog_items.id` 漂移与每次 upsert 的 `O(N²)` 虚表全扫，改为稳定 `rowid = item_id` 的 `O(log N)` 更新，并在启动时自动检测自愈历史漂移；
  - 重构 `local_dir.py` 扫盘链路，将磁盘探测、NFO/sidecar 读取、oshash 与 ffprobe 移出 SQLite 写事务并按 50 条分批提交，杜绝大库扫盘阻塞在线播片与读写请求；
  - 补齐 CORS `PATCH` 放行、修复看门狗守护循环静默吞异常（改为结构化日志），并将 `POST /mcp`、GIF 截取、字幕精译、镜像测速、Jvedio 导入、空目录清理与雷达网络请求全部 `asyncio.to_thread` 卸载出主事件循环；
  - 抽象全库通用 `migrate_user_canonical_key()` 动态扫描 `user.db` 全部含 `canonical_key` 表并在删除旧片前原子迁移合并（保留更高观看进度/评分/全部点赞剧照与子表零孤儿）。
- **播片 Remux 死锁与网盘风控加固 (`server/media/streaming.py`, `server/api/v1/m3_router.py`)**:
  - 修复 `_terminate_proc()` 先关 `stdout` 导致与流式 `stdout.read()` 争抢 `BufferedReader` 锁引发的取消死锁（改为先 `terminate/wait/kill/wait` 回收子进程再关管道）；
  - GIF 截取优先选择本地非网盘源，明确拒绝直连网盘/STRM 源跑 ffmpeg 防 115/CloudDrive2 风控。
- **安全、多用户 RBAC 隔离与 SSRF 防护 (`server/media/image_proxy.py`, `server/auth.py`, `server/rbac.py`, `server/api/v1/{router,m3_router,m35_router}.py`, `server/compat/m35_compat.py`, `server/domains/{search_stats_tier,media_experience}.py`, `server/ai/{vision,search_and_curate}.py`, `server/mcp/server.py`)**:
  - 修复图片代理 `url.startswith(base)` 导致的跨域名/跨跳转 `X-Emby-Token` 凭据泄露与并发 `.tmp` 竞态，缩略图远程拉图统一收口至受保护代理并无代理 DNS 失败即关闭；
  - 投屏令牌恢复真实签发用户状态/分库权限并绑定目标影片；片库列表与兼容流枚举先按分库权限过滤再签发播放直链；
  - 堵死 MCP `get_item_detail` 越权、MCP 口味/片单/追更硬编码 `user_id=1`、视觉频道越权、片段片单跨用户 IDOR、油猴令牌提权 `/mcp` 及普通只读用户误删共享字幕；补齐 `tests/test_audit_hardening_batch_a.py` 与 `tests/test_audit_hardening_batch_b.py` 共 29 条回归用例并同步 OpenAPI。

### Added & Fixed (总设计 49b5545 五大新能力全量落地 + gfriends 零点击内置化)
- **gfriends 默认内置化与零门槛别名维护 (`server/domains/creator_enrichment.py`, `server/api/v1/creators_router.py`, `apps/web/{index.html,app.js}`)**: `gfriends_enabled` 默认开启并内建 raw/jsDelivr 双源 7 天缓存自动同步；移除「一键接入 gfriends」和「本地名单文件」生硬文案，提供页面直接填写主名/别名即时归并、UTF-8 空白模板下载 (`GET /api/v1/metadata/creator-packs/template`)、个人别名表导出 (`GET /api/v1/metadata/creator-packs/export`) 及 YuNet 演员全身照/封面智能裁 400×400 人脸头像 (`POST /api/v1/creators/{id}/crop-avatar`)。
- **`avsubtitles.com` 第 3 默认字幕源 + 日字双飞轮 + `LTX` 洗版阶梯 (`server/ai/{subtitle_providers,subtitles}.py`, `server/api/v1/m35_router.py`, `server/db/canonical.py`, `server/providers/base.py`, `server/scraper/quality.py`)**: 预装 `avsubtitles` 日语原轴源，`lang_rank` 调整为 `chs < chs&eng < cht < jpn < eng`，`content_score` 针对 `lang_tag="jpn"` 启用 `_jp_ratio` 杜绝假名误扣分，自动批量寻源严格先查中字源再降级日字源；新增 `POST /api/v1/subtitles/translate` 按需分块精译中字/中日双语并按原字幕 `sha256` 永久缓存（绝不重复翻译）；`LTX` 独立为一级角标并确立 `原生无码/流出 > LTX > 常规破解 > 普通有码` 洗版阶梯。
- **五维追更雷达 + AVWIKI 曾用名 + 全网聚合发现搜 (`server/db/schema.py` USER V7, `server/ai/search_and_curate.py`, `server/api/v1/m3_router.py`)**: 新增 `radar_subscriptions`（演员/关键词/厂牌/导演/系列五维、默认 `new_only` 与 `DEFAULT_NOISE_EXCLUDE_PRESET` 过滤、AVWIKI 曾用名自动归并，且对既有 `radar_follows` 100% 向后兼容）与 `GET /api/v1/discover/federated` 多源并发聚合搜（直标已在库/可升 LTX/订阅池/墓碑/未入库）。
- **25 个全能 MCP 工具 + SSE 9 类实时遥控画布 (`server/mcp/{events,server,router}.py`, `server/api/v1/m3_router.py`, `apps/web/{index.html,app.js}`)**: 新增 `ClientEventHub`、`GET /api/v1/events/stream`（按用户隔离 SSE 推送）、`PUT/GET /api/v1/client-context`、7 天 `ai_stage_snapshots` 与 `avera://ai-stage/<id>` 深链、30 秒接入向导 `GET /api/v1/mcp/onboarding`；补齐 `query_catalog_advanced`、`list_libraries_and_groups`、`get_client_context`、`present_to_client`、`manage_subscriptions`、`search_and_fetch_subtitles`、`find_upgrade_and_dedup`、`run_housekeeping_preview` 达全量 25 工具且严格继承多用户分库权限。
- **高频实用工具箱 (`server/scraper/{mirrors,housekeeping}.py`, `server/db/import_jvedio.py`, `server/media/streaming.py`, `server/api/v1/m3_router.py`, `tests/test_design_49b5545_features.py`)**: 新增刮削镜像池并发测速与自动切源 (`POST /api/v1/scraper/mirrors/speed-test`)、Jvedio v4/v5 SQLite 只读干跑与一键迁入 (`/api/v1/migration/jvedio/*`)、空目录与孤儿 NFO/残图干跑清理入同卷 `.avera_recycle/` (`/api/v1/housekeeping/*`，只读盘优雅降级) 与 3/5/8s 720p 高清 GIF 截取 (`/api/v1/items/{id}/gif`，自动 LRU 上限 50 个防占盘)；同步 OpenAPI 至 509 条路径并补齐非 Mock 集成测试。

### Added & Fixed (已挂载大目录浏览下拉、开放元数据 API 实时连通测试、创作者词典零理解成本重做)
- **已挂载媒体大目录只读浏览 (`server/api/v1/router.py`, `apps/web/{index.html,app.js}`)**: 新增 `GET /api/v1/libraries/browse-mounts` 自动探测 `/media`、`/media2`、环境变量与现有本地库父目录并列出子目录（附网盘标识与 `suggested_content_type` 推荐），前端新增下拉菜单 + 「进入下级 ↘ / ↖ 返回全部大目录」浏览，告别盲填容器路径。
- **开放元数据 API 实时测试 (`server/domains/creator_enrichment.py`, `server/api/v1/creators_router.py`, `apps/web/{index.html,app.js}`)**: 新增 `AutoCreatorBootstrapService.test_provider()` 与 `POST /api/v1/metadata/providers/test`，支持对 StashDB / FansDB / Custom Stash-Box / ThePornDB / Bangumi / DLsite 做实时代理连通与密钥校验并返回毫秒耗时及 401/超时人话诊断。
- **零门槛头像库与名单自动识别导入 (`server/domains/creator_enrichment.py`, `apps/web/{index.html,app.js}`)**: `CreatorPackManager` 新增 `pack_format="auto"`（自动识别 JSON / gfriends `Filetree.json` / CSV / 纯文本每行 `艺名,别名,@账号`），前端改为「一键接入 gfriends 头像库」+「上传本地文件自动识别」并折叠高级手工区；补齐 `test_04_provider_test_auto_pack_and_browse_mounts` 并同步 OpenAPI。

### Added & Fixed (非 JAV「零手填」全自动元数据引擎、欧美追更雷达降重、国产 AI 漫剧系列折叠与插件自定义大类)
- **Schema V5、中文 AI 漫剧深度分集解析与插件自定义大类 (`server/db/{schema,connection}.py`, `server/media/classifier.py`, `server/plugins/manager.py`, `server/mcp/server.py`, `plugins-examples/custom_category_asmr/`)**：
  - `catalog.db` 升至 V5；`classifier.py` 新增运行时线程安全插件大类注册中心（禁止覆盖内置 8 大类），升级 `parse_episode_details()` 支持中文数字（`第十二集`→`E12`/`12.0`）、括号/P 号集数、多集合集范围（`第01-05集合集`→`sort_num=-1.0` 单独标注）与 AI 漫剧工作室提取；
  - `PluginManager` 暴露 `api.register_content_type()`（热重载清理与故障隔离），新增 `custom_category_asmr` 示例插件并更新 `get_plugin_sdk_spec` 文档。
- **开放元数据源客户端、零手填建档引擎与字段级锁定 (`server/scraper/{stashbox,tpdb,anime_dlsite}.py`, `server/domains/{cn_studios_seed.json,creator_enrichment.py,creators.py}`, `server/api/v1/creators_router.py`, `server/context.py`, `server/ingest/pipeline.py`)**：
  - 新增 `StashBoxClient`（StashDB / FansDB / 自定义 Stash-Box，支持本地 `oshash` 反查场景与演员发片日历）、`ThePornDBClient`、`BangumiClient`（免 Key）、`DLsiteClient`（`RJ`/`VJ`/`BJ` 免 Key）与离线 `cn_studios_seed.json`；
  - 新增 `MetadataProvidersConfigService`（密钥脱敏只写不回显）、`CreatorPackManager`（兼容 `avera_v1` / Stash JSON / `gfriends` / CSV）与 `AutoCreatorBootstrapService`（欧美同场景外部 ID 自动合并降重、高置信度零点击建档、可选 LLM 批量异名合并、本地 YuNet 人脸头像自动提取且严格跳过网盘/STRM）；
  - `CreatorHubService` 新增 `update_creator_with_lock()`、`merge_creators()` 与 `dismiss_creator_and_block()`（写 `creator_blocklist` 永久不复发）。
- **欧美/网黄追更雷达跨源降重 + AI 漫剧系列折叠 + 零表单感 Web 控制台 (`server/ai/search_and_curate.py`, `server/domains/{query_builder,smart_groups}.py`, `server/providers/{base,local_dir}.py`, `server/api/v1/{router,groups_router}.py`, `apps/web/{index.html,app.js}`, `tests/test_creator_auto_metadata_and_radar.py`)**：
  - `SearchAndCurateService` 升级欧美合集/BTS/预告降噪、跨源签名去重（StashDB+TPDB 同片只出 1 条）、本地库存三重核对并带 `search_query` 推入 `western_radar` 订阅池；
  - `UnifiedQueryBuilder` 新增 `series_collapse=true` 系列聚合卡，`SmartGroupService.list_episodes()` 升级数值排序与合集分离；`GET /api/v1/catalog/content-types` 动态返回内置 8 大类与全部插件大类；
  - Web UI 收起创作者手建表单、上线创作者详情微调锁定/合并/拉黑/追更弹窗、AI 漫剧系列折叠开关、开放元数据源与词典包配置卡、动态大类建库卡片与雷达搜词一键复制；新增 `tests/test_creator_auto_metadata_and_radar.py` 并重导 OpenAPI。

### Added & Fixed (建库先选大类引导 + 创作者/网黄中枢第一刀 + 本地抗重编码视觉指纹查重第二刀)
- **Schema V4 与 8 大标准内容类型契约 (`server/db/{schema,connection}.py`, `server/media/classifier.py`, `server/ingest/pipeline.py`, `server/scraper/quality.py`)**：
  - `catalog.db` 升至 V4：幂等扩展 `actors` 表增加 `creator_kind`/`social_handle`/`platform`/`auto_match_enabled`，新增 `video_fingerprints`（8 点比例 64 位切边 dHash + 滑动窗口关键帧序列 + 4 帧预览 + 帧率/码率/编码/水印扣分）与 `duplicate_candidates`（去重候选与永久忽略防复发）；
  - `classifier.py` 拆清 `cn`（国产厂牌）与 `cn_selfie`（国产自拍/网黄），为全部 8 大类提供 `CONTENT_TYPE_META` 行为配置（`scraper_mode`/`creator_centric`/`perceptual_dedup`/`default_view`/`hint`）；`pipeline.py` 支持 `cn_selfie` 直通跳过 JAV 刮削并自动生成 4 帧跳过片头预览图；`quality.py` 自动跳过 `cn_selfie` 避免与旧 JAV 洗版混杂。
- **创作者/网黄中枢、别名自动认领与社交旁车吸收 (`server/domains/creators.py`, `server/media/fingerprint.py`, `server/providers/local_dir.py`, `server/domains/smart_groups.py`, `server/api/v1/creators_router.py`)**：
  - 新增 `CreatorHubService`、`clean_selfie_filename()`、`detect_watermark_penalty()`（支持排除「无水印/去水印」防误伤）、`parse_sidecar_social_meta()` 与 `match_creators_for_path()`；扫描本地自拍/非 JAV 目录时自动吸收同目录 `.info.json`/`.json`/`.txt` 并按文件名+父目录自动认领已知网黄；
  - 暴露 `GET/POST /api/v1/creators`、`GET /api/v1/creators/suggestions`（冷启动高频词聚类推荐）、`POST /api/v1/creators/claim-suggestion` 与 `GET /api/v1/creators/{id}`；`SmartGroupService.recommend_starter_groups()` 同步推荐 `🔥 国产自拍 / 网黄`。
- **本地抗重编码 3 模式视觉指纹查重 (`server/media/vhash.py`, `server/api/v1/creators_router.py`, `server/context.py`, `server/app.py`)**：
  - `vhash.py` 实现切外圈 6% 边抗角落水印的 64 位 dHash（`compute_frame_dhash` 使用 `gray.tobytes()` 零弃用告警）、跳过前 15% 片头的 8 点比例指纹与自适应步长滑动窗口关键帧比对（完整覆盖 `exact_reencode`、`intro_shifted` 与 `subclip_in_compilation` 三种模式）；
  - `PerceptualDedupService` 严格跳过 `is_cloud_mount=True` 与 `.strm`（零读取防风控）；暴露 `POST /api/v1/dedup/index`、`POST /api/v1/dedup/scan`、`GET /api/v1/dedup/candidates` 与 `POST /api/v1/dedup/candidates/{id}/resolve`（`merge_fold` 无损合并来源与用户记忆 / `dismiss` 永久忽略）。
- **Web 控制台建库分类卡片、按创作者浏览与左右视觉查重工作台 + 真 ffmpeg 回归 (`apps/web/{index.html,styles.css,app.js}`, `tests/test_creator_hub_and_perceptual_dedup.py`, `packages/api-schema/openapi-v1.json`)**：
  - 「接入」页新增 9 宫格大类引导卡片与实时行为说明并在目录卡片显示已锁定大类徽标；「片库」页新增 `🎬 按影片 | 👤 按创作者` 视图切换、冷启动推荐条、快捷新建与别名认领栏；「洗版与整理」页新增国产自拍/网黄视觉去重左右 4 帧对比工作台；
  - 新增 `tests/test_creator_hub_and_perceptual_dedup.py` 使用真实 `ffmpeg` 合成 720p 原版、360p 角落水印重编码改名版、前置 4 秒彩条片头版、26 秒大合集嵌入版与不同场景对照视频，端到端实证 3 模式 100% 检出、零误报、推荐保留原版、无损合并收藏、永久忽略与网盘零读取；重导 OpenAPI（475 paths）。

### Added & Fixed (第一性原理统一媒体底盘 V2：OSHash 抗改名移动、7 大内容类型、物化智能分组与隐私隔离、聚类分诊与极简重做)
- **数据模型与指纹/分类内核 (`server/db/{schema,connection}.py`, `server/media/{fingerprint,classifier}.py`, `server/providers/{base,local_dir}.py`, `server/scraper/cropper.py`, `server/ingest/pipeline.py`)**：
  - `catalog.db` 升至 V3：为 `catalog_items` 增补 `media_orientation`/`episode_group_key`/`episode_no`/`classification_confidence`/`classification_reason`/`has_metadata`，为 `catalog_sources` 增补 `oshash`/`rel_path`/`video_width`/`video_height`，新增 `smart_groups` 与 `group_members` 物化索引表；
  - `fingerprint.py` 实现本地高速 64 位 `compute_oshash()`（自动跳过全零空壳文件与网盘/STRM）、`compute_rel_path()`、旋转感知 `probe_video_meta()` 与无封面本地片 20% 非黑帧自动抽图 `extract_smart_frame_poster()`；`local_dir.py` 接入搬家/改名原地自愈（`healed_moved_files`）与字节完全相同副本归并（`deduped_oshash_copies`），同时严格禁止合并不同显式标准番号；
  - `classifier.py` 实现四级优先级 7 类型分类器（锁定 > 目录 `default_content_type` 保底 > 无目录依赖固有特征与 OVA/剧集解析 > 防收件箱刷屏智能分流），清晰非 JAV 内容直通入库不打扰 JAV 刮削与收件箱；`smart_crop_poster()` 增加 `allow_dvd_spine_lock` 参数避免误切里番/欧美/国产封面。
- **物化智能分组、Deny > Allow 隐私隔离与聚类分诊 (`server/domains/smart_groups.py`, `server/domains/{query_builder,search_stats_tier}.py`, `server/ai/{search_and_curate,shorts}.py`, `server/scraper/{quality,triage}.py`, `server/api/v1/{groups_router,m2_router,router}.py`, `server/context.py`, `server/app.py`)**：
  - 新增 `SmartGroupService` 与 `/api/v1/groups*`、`/api/v1/catalog/content-types`、`/api/v1/catalog/reclassify-auto`、`/api/v1/catalog/items/batch-reclassify`、`/api/v1/catalog/items/{ck}/promote`、`/api/v1/catalog/items/{ck}/episodes` 接口；文件夹筛选以 `{library_key, rel_prefix}` 存储，彻底抗换盘/改挂载根；
  - `private` 分组在片库列表、搜索联想、热门标签、三维智能搜片、每日推荐、首页横幅、刷一刷与统计中执行 Deny > Allow 硬隔离；`hide_home` 与 `clip` 短片不污染长片统计、每日推荐与洗版查重；
  - `TriageInboxService` 新增 `list_clusters()` 与 `resolve_cluster()`（`GET /api/v1/triage/clusters` & `POST /api/v1/triage/cluster-resolve`），按广告前缀与父目录聚合一键批量学习重刮或整批改归类并记住目录默认类型。
- **极简去文字墙 Web UI 与 12 场景对抗回归 (`apps/web/{index.html,styles.css,app.js}`, `tests/test_unified_media_chassis_v2.py`, `packages/api-schema/openapi-v1.json`)**：
  - 「片库」页全面改为「顶部置顶分组条 + 3 行图标化筛选（类型/目录/特征）+ 实时计数 4 封面预览一键存为分组 + 零空分组推荐 + 2:3/16:9/9:16 自适应网格」；「接入」页新增目录默认类型下拉与存量一键自动归类；「刮削」页新增聚类批处理卡片；详情弹窗新增改类型加锁、提升正式番号合并、踢出分组与多集列表；
  - 新增 `tests/test_unified_media_chassis_v2.py` 完整覆盖 12 类刁钻用户场景（全仓 91/91 `pytest` 通过），重导 OpenAPI（467 paths）。

### Added & Fixed (四层「片库/媒体库/资源库/片单」定型、Emby 原生手感自建指定文件夹/规则媒体库)
- **自建媒体库引擎与一级子目录探测 (`server/domains/query_builder.py`, `server/api/v1/router.py`, `packages/api-schema/openapi-v1.json`)**：`_catalog_snapshot()` 新增 `_matches_virtual_library()` 实时计算所有 `provider="virtual"` 自建媒体库归属并附带 `library_item_counts()`（版本戳含 `libraries.updated_at` 修改即生效）；`GET /api/v1/libraries` 新增 `role=all|media|resource` 过滤与 `is_virtual`/`is_resource`/`show_as_media_library` 字段；新增 `POST /api/v1/libraries/inspect-subfolders` 供一键挑子文件夹；重导 OpenAPI 并补齐端到端单测（`tests/test_smart_migration_paths.py`）。
- **四层控制台体验升级与 Emby 选库 UI 修复 (`apps/web/{index.html,styles.css,app.js}`, `server/providers/emby_jellyfin.py`)**：「片库与媒体库」页顶部新增「媒体库分栏」与「我的片单」双栏筛选；「资源库管理」页支持添加/编辑底层资源库（含「是否同时作为同名媒体库展示」开关）与「自建媒体库」抽屉（多行指定文件夹 + 一键读取子文件夹勾选 + 多资源库合并 + 可选自动归类规则）；修复 `.emby-view-item` / `.inline-check` 横排样式、真实 Emby 影片数统计与中文紧贴 `JAV` 识别。

### Added & Fixed (临时竖版裁切 + 刮削自动补齐官方海报、Emby 记忆与元数据互补、彻底拆分「片库与片单」与「媒体库」)
- **两段式竖版海报补齐 (`server/scraper/cropper.py`, `server/api/v1/router.py`, `server/caretaker/service.py`)**：`smart_crop_poster()` 支持自定义前缀与哈希缓存命中秒返；`GET /api/v1/media/thumb/{item_id}` 对空 `poster_path` 回退 `fanart_path` 的竖版档位（`thumb_sm`/`thumb_md`）自动生成 `v3_temp_poster_*.webp` 临时人脸裁切图；`CaretakerService.run_job("poster_audit")` 优先巡检空海报与 `v3_temp_poster_` 影片，先调 `self.scraper.scrape_number()` 拉取官方原生竖版海报（`v3_official_poster_*.webp`）替换临时裁切，离线时回退临时裁切并持续等待后续自动升级。
- **Emby 混用模式无损补齐元数据 (`server/providers/emby_jellyfin.py`)**：`sync_mode="memory_only"` 在零重复片源前提下额外非破坏性补全缺失的 `plot`/`studio`/`release_date`/`tags`/`scores`（严守 `locked_fields_json`）。
- **厘清「片库（作品档案） / 媒体库（资源） / 片单（纯元数据集合）」控制台架构 (`apps/web/{index.html,styles.css,app.js}`)**：拆分 `#tab-catalog`（作品档案海报墙 + 顶部「我的片单」纯元数据集合浏览与新建）与 `#tab-libraries`（纯资源媒体库增删改与后台自动刮削流水线），新增三栏概念说明条明确解释 AVera「资源挂在数据下」与 Emby 的本质差异；补齐竖版裁切断言与 Emby 元数据补全单测（`tests/test_smart_migration_paths.py`）。

### Fixed & Added (根治桌面端演员/封面打叉、Emby 精准选库防混入与混合工作流去重、媒体库统一增删改)
- **根治多端演员头像与影片封面打叉 (`server/domains/discovery.py`, `server/domains/query_builder.py`, `server/media/media_optimizer.py`, `server/providers/legacy_amane.py`, `server/api/v1/router.py`, `server/context.py`)**：全部演员头像字段统一经 `public_image_url()` 签名输出；`MediaSlimmerService` 保护并刷新 `actors.avatar_path`；`repair_legacy_media_urls()` 接入只读 `legacy_resources_dir` 多核恢复缺失本地演员头像与封面至 WebP；`query_builder.py` 与 `get_catalog_item` 对仅含 `fanart_path` 的影片自动回退展示封面；`/api/v1/media/asset`、`/api/v1/media/thumb/{id}` 与 `public_image_url` 增加 `.jpg`→`.webp` 透明兜底。
- **Emby / Jellyfin 分库勾选防混入正经影视与混合工作流零重复 (`server/providers/emby_jellyfin.py`, `server/api/v1/router.py`, `apps/web/{index.html,styles.css,app.js}`)**：新增 `list_views()`（按库名与 `CollectionType` 标出成人/JAV 库与正经剧集/电影库）及 `POST /api/v1/libraries/emby/preview-views`；`sync_library()` 支持 `selected_view_ids`、`only_jav_pattern` 与 `sync_mode="memory_only"`（按规范化路径 → 文件名 → `canonical_key` 三级精准匹配已有影片，只合收藏/已看/播放次数/进度/评分，零重复片源），`full` 模式亦自动跳过与本地盘重复的同一物理文件。
- **统一「媒体库」编辑与安全移除 + 5 大 JAV 生态迁入引导 (`server/api/v1/router.py`, `apps/web/{index.html,styles.css,app.js}`, `packages/api-schema/openapi-v1.json`)**：`GET /api/v1/libraries` 补充 `item_count`，`PUT /api/v1/libraries/{key}` 支持改名/改路径/改 Emby 选库与同步模式，新增 `DELETE /api/v1/libraries/{key}`（只清目录索引与孤立影片，绝不删硬盘文件且 100% 保留 `user.db` 个人记忆）；重导 OpenAPI（451 paths）并补齐端到端单测（`tests/test_smart_migration_paths.py`）。

### Added & Fixed (多平台零风险迁入、单趟直转高清 WebP 搬家、10 倍速全用户无损瘦身、片源卡片去重与空间次级明细)
- **单趟直转高清 WebP 搬家 (`server/db/migrate_v3.py`, `server/providers/legacy_amane.py`)**：`import_catalog()` 新增返回全量唯一引用资源 `referenced_all_rels`（涵盖海报、横图与单源最优全部唯一剧照，零截断）；`migrate()` 新增默认 `resources_mode="smart_webp"`，多核并行从 `:ro` 旧目录直转 `.webp` 落地并一次性更新 `catalog_items` 引用（带 `finally:` 暂停原子刷库），零孤图、零多站重复、零二次落盘。
- **10 倍速全用户多核无损瘦身与自动自愈 (`server/media/media_optimizer.py`)**：`transcode_image_to_webp` 改用 `method=1` + 按 EXIF 条件旋转 + `BILINEAR` 缩放；`MediaSlimmerService` 改用多核并行转换（`min(8, cpu_count)`）+ 实时速率与 ETA + 每 1,000 张定期刷库 & `finally:` 暂停必刷库；阶段 1 新增 `.jpg`→`.webp` 已转文件引用自愈，阶段 2 同步覆盖 AVera 自建 `assets/posters/` 与 `assets/stills/`（全用户通用，绝对不碰用户媒体盘）。
- **多平台零风险引导、重复片源卡片修复与空间管理次级明细 (`apps/web/{index.html,styles.css,app.js}`, `server/domains/search_stats_tier.py`)**：首页搬家页改为 4 张身份切换卡片并内置 Emby/Jellyfin 与本地 NFO 快捷只读接入面板；`loadLibraries()` 与 `loadCatalog()` 补并发序号防抖并把清空 DOM 移至 `await` 之后彻底根治 2 倍重复卡片，同步升级为双栏 `.library-card-grid`；`storage_report()` 在 4 大 `groups` 中补齐 `sub_items` 子项数组，Web 卡片新增可折叠「查看细项分布」明细与临时缓存单项清理；补齐单趟 WebP 搬家、次级明细与全用户自愈瘦身单测（`tests/test_smart_migration_paths.py`）。

### Added & Fixed (统一 WebP 本地化瘦身、4 块极简空间管理、扫盘防误入与网盘防风控、收件箱批量、演员性别修复)
- **统一单源去重（不限剧照数）+ 高清 WebP 本地化 + 无损瘦身 (`server/media/media_optimizer.py`, `server/scraper/{normalizer,engine}.py`, `server/domains/search_stats_tier.py`, `server/api/v1/m35_router.py`, `server/context.py`)**：刮削与搬家均选单一最优源完整保留全部唯一剧照（不截断、不 3 倍重复），新刮削封面/横图/剧照自动落盘本地 WebP；`MediaSlimmerService` 后台持久化执行孤图/重复图清理与原地 WebP 压缩并原子刷新全部片库与视觉向量引用；`storage_report()` 新增 4 块用户向 `groups` 与 `temp_cache` 一键清空。
- **扫盘屏蔽花絮目录、网盘防风控、流水线实时可见与收件箱批量 (`server/providers/local_dir.py`, `server/scraper/triage.py`, `server/api/v1/{router,m2_router}.py`, `server/ingest/pipeline.py`, `apps/web/{index.html,styles.css,app.js}`)**：屏蔽 `IGNORED_SUBDIR_NAMES` 与 `_SIDECAR_VIDEO_STEM_RE` 并新增 `purge_misclassified_sidecar_items()`；网盘库扫描跳过已入库路径免读 `.nfo` 与 `stat`；片库页新增后台自动刮削流水线实时队列面板；收件箱新增全选批量重刮/私藏/忽略与一键清理误扫短片。
- **完整迁移旧版演员性别、生日、头像与别名 (`server/providers/legacy_amane.py`)**：`LegacyAmaneProvider._sync_legacy_actors()` 从旧 `amane.db` 同步 `actors` 与 `actor_aliases`（`female`/`male`/`unknown`、生日、头像、三围简介、外部 ID），在全量导入与 2 秒修复接口中同步生效；重导 `packages/api-schema/openapi-v1.json`（450 paths）并补齐端到端单测。

### Fixed & Added (旧版海报列表解析修复、智能精简图包搬运与全量空间账本/安全瘦身)
- **修复旧版列表格式封面/横图与 `/api/resources/` 映射 (`server/providers/legacy_amane.py`, `server/context.py`, `server/db/migrate_v3.py`, `server/api/v1/router.py`)**：
  - `_pick_first_url()` 与 `_flatten_extrafanart()` 兼容 JSON 列表/字典/字符串并自动去重 DMM `http://` vs `https://` 重复剧照；结合旧 `amane.db` `resources` 表自动将 `/api/resources/<hash>` 解析至 `assets/resources/<rel>`；
  - 新增 `resources_mode`（`referenced_only` | `all` | `skip`）与 `POST /api/v1/migration/repair-posters`（2 秒为已迁库补齐封面/横图并严格尊重 `locked_fields_json`），重导 `packages/api-schema/openapi-v1.json`（446 paths）。
- **全量空间账本与后果透明安全清理 (`server/domains/search_stats_tier.py`, `apps/web/{index.html,styles.css,app.js}`)**：
  - `storage_report()` 升级为 11 类全资产盘点（消除 20 GB 旧图包与 `img_proxy_cache` 隐身盲区，兼容 `play-cache` 目录），自动核对 `catalog_items` 与手工覆盖锁定核心引用海报（`legacy_resources_posters` 拒绝清理返回 `409`），其余冗余剧照与孤图归入 `legacy_resources_cache` 支持安全一键释放并自动清掉空分片目录；
  - Web「备份与清理」页上线可视化空间账本（总占用 / 可安全一键释放 / 受保护核心 / 磁盘剩余 + 逐项来源与清理后果卡片 + 确认弹窗）；补齐端到端单测（`tests/test_smart_migration_paths.py`, `tests/test_m35_domains_and_compat.py`）。

### Added & Fixed (断点续传阶段/分片直跳与日志表零重复去重)
- **阶段与分片级断点直跳 (`server/db/migrate_v3.py`, `server/api/v1/router.py`, `tests/test_smart_migration_paths.py`)**：持久化记录 `completed_stages` 与 `completed_shards`，`POST /api/v1/migration/resume` 针对同源全量迁移自动向 `migrate()` 传入 `skip_stages` 与 `skip_resource_shards`，已完成阶段 0 毫秒跳过、已完成图片分片免 `scandir`/`stat` 直接跳过，仅从中断分片继续并原子修复残缺文件；同步为 `subtitle_version` 与 `llm_usage_log` 补齐幂等查重，新增单测验证直跳与全表零重复。

### Fixed (首次启动引导防占位符密码绕过)
- **清理 `.env.example` 与占位符密码拦截 (`deploy/.env.example`, `server/auth.py`, `tests/test_multi_user_rbac.py`)**：注释掉默认生效的 `AVERA_ADMIN_PASSWORD=<SET_YOUR_PASSWORD>` 并说明默认由首次打开界面引导创建首位管理员；`AuthService.ensure_initial_admin()` 忽略 `<...>` 尖括号占位符、常见模板词（`set_your_password`/`your_password`/`changeme` 等）与短于 6 位的值，并新增回归单测验证真实强密码仍支持无人值守初始化且永久锁死 `/api/v1/auth/setup`。

### Fixed & Added (搬家任务防刷新丢失、断点续传、分片并行搬运与安全暂停)
- **SQLite 持久化状态机、重启自动恢复与安全暂停/续传 (`server/db/migrate_v3.py`, `server/providers/legacy_amane.py`, `server/api/v1/router.py`)**：
  - 将 `LegacyMigrationEngine` 进度、4 阶段时间轴、速度/ETA、请求参数与结果报告节流持久化至 `user.db` `app_settings`（key `migration_job_state`）；服务重启时自动将未完成 `running` 态转为可续传 `interrupted` 态；
  - 新增 `POST /api/v1/migration/cancel`（在批次与文件检查点优雅停止，且 `import_catalog` 每 500 部提交防丢进度）与 `POST /api/v1/migration/resume`（复用原参数跳过已迁数据与同大小文件）；重复发起 `async_mode=true` 自动接回进行中的任务而非报 409；
  - `_copy_or_link()` 升级为大小校验 + `.avera.tmp` 原子替换防中断损坏；`_migrate_disk_assets()` 按顶层分片目录排序并启用 4 线程并行复制与线性分片 ETA，新增 `include_resources` 极速选项；新增重启恢复、原子修复损坏文件与极速模式集成测试（`tests/test_smart_migration_paths.py`）并重导 `packages/api-schema/openapi-v1.json`（445 paths）。
- **Web 搬家向导刷新无损恢复与全站进度胶囊 (`apps/web/{index.html,styles.css,app.js}`)**：页面刷新、重新登录或切回搬家页自动恢复进行中/已完成/已暂停/已中断状态与结果报告；顶部栏新增全站悬浮进度胶囊（切到片库或其他标签也可随时看百分比并一键跳转回来）；进度卡片新增 4 阶段状态清单、速率与预计剩余时间、安全暂停与断点续传按钮及旧缩略图缓存策略选择器，轮询遇瞬时网络抖动支持连续 10 次重试不中断。

### Fixed & Added (搬家预检秒级加速与全流程实时进度条)
- **消除 NAS 大目录干跑卡顿 (`server/db/migrate_v3.py`, `server/providers/legacy_amane.py`)**：`_dir_stats()` 改用有界 `os.scandir`（上限 2,000 文件 / 0.45s 时间预算，超限标 `truncated: true` 秒返）；`dry_run()` 复用单次 `open_legacy_ro(amane.db)` 连接且每库抽检 3 样本、2 命中即快速放行；`_default_media_mount_roots()` 自动兼容 `/media2` 等多挂载根。
- **全流程实时进度条 (`server/db/migrate_v3.py`, `server/api/v1/router.py`, `apps/web/{index.html,styles.css,app.js}`)**：新增后台异步任务调度与 `GET /api/v1/migration/progress`（覆盖 `amane.db` 每 150 部、个人表与磁盘资产每 200 份文件实时汇报），Web 搬家向导展示暗夜蔷薇实时进度条与耗时，页面刷新可自动接续轮询；补齐异步进度单测并重导 `packages/api-schema/openapi-v1.json`（443 paths）。

### Fixed (多用户 RBAC 红队全接口复核 4 项收口)
- **搜索联想与兼容智能搜索补齐分库硬过滤 (`server/domains/search_stats_tier.py`, `server/api/v1/m35_router.py`, `server/compat/m35_compat.py`)**：`GET /api/v1/suggest`、`GET /api/user/suggest` 与 `GET /api/user/search/smart` 接入 `resolve_allowed_library_keys`，受限账号不再通过搜索联想或兼容智能搜索看到未授权媒体库影片、演员或标签。
- **分类与热门标签接口补齐分库硬过滤 (`server/domains/query_builder.py`, `server/domains/discovery.py`, `server/api/v1/m35_router.py`, `server/compat/m35_compat.py`)**：`GET /api/v1/facets/top`、`GET /api/v1/facets/{kind}`、`GET /api/user/facets/{kind}` 及对应 `facet/media` 全部按 `allowed_library_keys` 过滤，杜绝私人库独有标签与系列泄露。
- **修复 `GET /api/v1/search/expand` 500 崩溃 (`server/api/v1/m35_router.py`, `server/domains/search_stats_tier.py`, `server/compat/m35_compat.py`)**：修正误调用 `expand_query` 为 `expand_search` 并同步接入 `allowed_library_keys` 分库过滤。
- **固定新片飞轮单测确定性 (`tests/test_auto_ingest_pipeline.py`)**：在 `run_incremental_local_scans` 与 `drain_sync()` 前先停后台 worker 消除偶发竞态，并在 `tests/test_multi_user_rbac.py` 补全上述分库与 `expand` 回归断言。

### Added (搬家向导影片盘路径智能抽检与自动接通)
- **前置样本抽检与自动寻址 (`server/db/migrate_v3.py`, `server/api/v1/router.py`, `apps/web/{index.html,app.js}`)**：
  - `LegacyMigrationEngine.dry_run()` 自动读取旧版 `amane.db` 每个媒体库的样本影片路径，先直验当前路径，未命中时对常见挂载根目录执行受限浅层扫描（深度 ≤3、最多 240 目录、云盘安全），按真实样本文件命中自动推导 `old_prefix → new_prefix` 映射并返回 `media_path_summary` 与 `auto_path_mappings`；
  - 新增 `POST /api/v1/migration/verify-media-path` 支持在向导内手填目录时实时抽检样本（并自动纠偏常见“填了父目录”问题）；
  - `POST /api/v1/migration/run` 与 `/incremental` 支持直传 `path_mappings` 于导入前写入并生效，搬家完成立即可播；新增 `POST /api/v1/path-mappings/auto-detect` 与 Web 设置页一键自动找回按钮，支持先搬个人数据、日后挂盘再一键接通；新增 `tests/test_smart_migration_paths.py` 并重导 `packages/api-schema/openapi-v1.json`（442 paths）。

### Added (Emby 级多用户管理、分库授权与细粒度能力开关 · DESIGN_CLIENTS_PARITY.md §4.2.1)
- **平滑用户模型扩展与按用户预算追踪 (`server/db/schema.py`, `server/db/connection.py`, `server/ai/llm_core.py`)**：
  - 新增 `USER_SCHEMA_V6_COLUMNS` 幂等列校验与 `USER_SCHEMA_V6` 索引迁移，兼容既有 `user.db`（自动将已有 `admin` 的 `can_edit_meta` 置 `1`）；`LLMCore.chat_complete` 与 `_log_usage` 支持按 `user_id` 记账并新增 `today_user_cost_usd()` 支撑个人 AI 日消费上限硬拦截。
- **完整多用户管理、自助服务与免登录选人 (`server/auth.py`, `server/api/v1/router.py`)**：
  - 管理员接口：`GET/POST /api/v1/users`、`GET/PATCH/DELETE /api/v1/users/{id}`、`POST /api/v1/users/{id}/reset-password`、`POST /api/v1/users/{id}/disable`（停用即刻吊销该用户全部 `device_sessions`/`scoped_tokens`/`cast_tokens`）、`GET /api/v1/admin/sessions`（全服活跃设备视图，严禁泄露明文 `session_id`）、`GET/PUT /api/v1/admin/auth-settings`（`hide_users_on_wan` 默认开启、`hide_all_public_users`、`session_limit_policy`）。
  - **最后管理员硬保护**：强制拒绝删除、停用或降级全服最后一位启用状态 `admin`（返回 `409`）。
  - 自助与选人接口：`PUT /api/v1/users/me/profile`、`POST /api/v1/users/me/password`（验旧密 + 新密 ≥6 位）、`GET /api/v1/auth/me`（全量能力开关）、`GET /api/v1/auth/public-users`（仅返回启用且未隐藏用户的 `{id, username, display_name, avatar_url}`，外网来源默认自动隐藏，零泄露敏感元信息）。
- **全链路服务端硬执行 (`server/rbac.py`, `server/api/v1/{router,m2_router,m3_router,m35_router}.py`, `server/compat/{router,m35_compat}.py`, `server/domains/{query_builder,discovery}.py`, `server/ai/{search_and_curate,shorts,subtitles}.py`, `server/media/streaming.py`)**：
  - **分库硬过滤**：支持按 `library_key` 或数字 `libraries.id` 配置 `allowed_library_ids`，统一硬过滤片库列表、影片查询、首页（含继续观看/横幅/自由池/每日推荐）、三维搜片、刷一刷、批量查重、详情、播放/下载、缩略图与字幕接口，越权直访一律返 `403`。
  - **五大能力开关硬拦截**：新增 `GET /api/v1/media/download/{source_id}` 与 `?download=1` 受 `can_download` 拦截（`403`）；消费型 AI 任务（轻小说故事、剧情拆解、批量补译）受 `can_use_ai`（`403`）与 `ai_daily_budget_usd`（`429`）双重拦截；投屏链接与口令受 `can_cast` 拦截（`403`）；`can_edit_meta=1` 放行授权库内元数据与封面编辑；`max_concurrent_sessions > 0` 在登录建会话超限时自动踢出最早会话并返回显式提示（或按策略返 `429` 拒绝）。
  - 新增端到端集成测试 `tests/test_multi_user_rbac.py`（5 组全覆盖用例）并重导同步 `packages/api-schema/openapi-v1.json`（440 paths）。

### Fixed (真实 NAS Docker 部署与迁移 4 项实锤问题修复)
- **修复 `Dockerfile` 全平台构建阻断 (`pyproject.toml`, `deploy/Dockerfile`)**：补充 `[tool.setuptools.packages.find] include = ["server*"]` 并 `COPY pyproject.toml VERSION AGENTS.md /app/`，实测隔离目录 `pip wheel --no-deps` 成功打出 `avera_server-0.3.5-py3-none-any.whl`。
- **修复 `:ro` 挂载下 WAL 模式 `user.db` 读取脆弱点 (`server/providers/legacy_amane.py`)**：升级 `open_legacy_ro()`——检测到同目录 `-wal` 或普通 `:ro` 打开失败时，自动将 `.db` + `-wal`/`-shm` 只读复制至临时可写快照目录并完整回放 WAL（零写入旧目录、退出即自动清理临时快照），彻底根治无 `-shm` 报错与 `immutable=1` 漏读最新事务。
- **补齐独立 `amane-resources` 缩略图目录迁移 (`server/db/migrate_v3.py`, `server/config.py`, `deploy/compose.dev-sandbox.yml`, `deploy/.env.example`)**：新增 `AVERA_LEGACY_RESOURCES_DIR` 与 `:ro` 挂载 `/legacy/amane-resources:ro`，空目录时优雅回退至 `amane/data/resources` 或同级 `../amane-resources`。
- **优化 Docker 迁移向导免手填映射路径 (`server/api/v1/router.py`, `apps/web/{index.html,app.js}`)**：新增 `GET /api/v1/migration/auto-detect` 并允许 `MigrationPayload.legacy_dir` 留空自动采用已挂载目录；Web 控制台识别到已挂载旧数据后直接展示绿牌摘要并默认折叠路径输入框，无需用户手输容器映射路径。

### Added (Emby 级零配置局域网自动发现 · DESIGN_CLIENTS_PARITY.md §4.3.1)
- **局域网发现服务 (`server/network/discovery.py`)**：
  - 持久化永久 `server_id`（双写 `db_dir/.server_id` 与 `app_settings`），跨重启与 NAS 换 IP 恒定不变，支撑客户端按 `server_id` 去重与断连 1 秒自愈找回新 IP。
  - **三通道并举**：① `UDP 8781` 广播应答器（同时兼容纯文本 `AVERA_DISCOVER_V1` 与带 `nonce` 的 JSON 探测，Windows `WinError 10054` 免疫、防超长噪声包）；② 标准 mDNS / Bonjour（`_avera._tcp.local.`，优先 `zeroconf` 并内置零依赖纯 Python RFC 6762 组播应答 + 退场 TTL=0 广播）；③ 免登录最小脱敏 `GET /api/v1/discover`（严格仅返回 `service`/`server_id`/`server_name`/`version`/`port`/`sandbox_mode`/`setup_required` 及显式配置的 `advertise_url`/管理员勾选共享时的 `wan_url`，零泄露任何片库/片名/用户名）。
  - **管理配置与容器模板 (`server/api/v1/router.py`, `server/config.py`, `deploy/*`)**：新增管理员 `GET/PUT /api/v1/network/discovery` 支持免重启热启停与参数修改，支持 `AVERA_DISCOVERY_ENABLED=0` 一键彻底关闭；同步更新 `deploy/Dockerfile`、`deploy/compose.standalone.yml`、`deploy/compose.dev-sandbox.yml`、`deploy/.env.example` 映射 `8781/udp`；新增集成测试 `tests/test_lan_discovery.py` 并重导 `packages/api-schema/openapi-v1.json`。

### Added (订阅池分池自动推送/批量决策 + 插件宿主增强 + MCP AI 自然语言造插件)
- **订阅池分池策略与批量决策 (`server/ingest/pool.py`, `server/api/v1/m3_router.py`, `server/db/schema.py`)**：
  - 新增 `pool_channels` 表与 `GET/PUT /api/v1/pool/channels`（及 `PUT /api/v1/pool/channels/{channel}`），支持 5 个内置频道及任意自定义子池（如 `custom:<slug>`、`ltx_cracked`），每池独立配置 `dispatch_mode`（`manual_review` 默认人工筛选 | `auto_push` 自动转 `wanted` 并触发 `on_wanted`）及 `auto_push_filters`（`blocked_keywords`、`skip_compilations`、`max_per_run`、`require_links`）。
  - 新增 `POST /api/v1/pool/items/batch-decide`（支持批量 `want | tombstone | defer` 与可选 `trigger_action` 触发插件动作，逐条返回执行与推送回执，危险动作保持管理员校验）。
- **增强 `PluginHostAPI` (`server/plugins/manager.py`, `server/caretaker/service.py`, `server/context.py`)**：
  - 向插件开放 `api.ingest_pool`（入池 + 多番号拆分/库存对账/墓碑去重/按池 `auto_push`）、`api.register_schedule`（直挂 `CaretakerService` 调度与 SLA 看门狗且防覆盖内置任务）、`api.get_http_client`（复用 `ProxyRouter` 四通道分流代理）、`api.get_resources`（读取已嗅探优选磁力/ED2K），并内置隔离沙盒干跑引擎 `sandbox_test_plugin`。
- **MCP 4 项自然语言造插件工具 (`server/mcp/server.py`, `server/config.py`)**：
  - 新增 `get_plugin_sdk_spec`（`read`，下发六槽位 Schema、`PluginHostAPI` 全部签名、`format: "password"` 安全铁律与 `sources+actions` 完整样板）、`write_plugin_draft`（`admin`，强制 `AVERA_MCP_ALLOW_PLUGIN_WRITE=1` 默认关闭保护 + 严格 slug/路径穿越与主仓防写护栏 + `format: "password"` 校验 + `dry_run=true` 两段确认）、`test_plugin_sandbox`（`admin`，隔离校验与回调干跑并回传完整栈）与 `reload_plugins`（`admin`，热重载上线）；新增集成测试 `tests/test_pool_channels_and_mcp_plugins.py` 并重导 `packages/api-schema/openapi-v1.json`。

### Added (新片入库全自动飞轮 · DESIGN_CARETAKER_ECOSYSTEM.md §1.5)
- **统一异步编排器 (`server/ingest/pipeline.py`)**：新增持久化状态机与后台单飞工作线程 `AutoIngestPipeline`（重启自动恢复中断任务），四棒各自支持 `immediate | night_only | off` 独立配置（落 `app_settings`，暴露 `GET/PUT /api/v1/ingest/pipeline/config` 与 `GET /api/v1/ingest/pipeline/status`）：
  - **第 1 棒**：有 NFO 秒吸收 `tier0_status='complete'`、裸视频异步 Tier 0 即时刮削（失败自动进 `scrape_triage_inbox`）、脏命名（`is_non_standard=1`）直接进分诊箱；触发 `on_ingest`/`on_scrape_done`、自动调用 `pool.reconcile_fulfilled()` 核销心愿并继承 `ingest_note`、多版本自动检测洗版候选、非只读非网盘库在显式开启 `organizer.enabled=1 && auto_on_tier0=1` 时自动规范整理。
  - **第 2 棒**：零成本秒级预热 OKLCH 氛围色卡、128KB 图片尺寸探针与 `banner_ok` 标志、外挂字幕关联及本地物理库 1 秒无损抽内嵌软字幕（`is_cloud_mount=1` / `.strm` 严格跳过 `ffmpeg`）。
  - **第 3 棒**：无字幕新片优先调用内置 `xunlei` + `javzimu` 择优拉取（v3 ≥ 75 落库），`-C` 硬字幕自动标 `analysis_only=1` 防双层重影。
  - **第 4 棒**：受双池预算与 7 道保险丝保护的日文标题/简介自动补译 + `catalog_fts` 刷新、≥30 行字幕自动调用 `analyze_chapters()` 生成剧情章节/AI 标签/金句（严格禁预跑视觉轻小说故事模式，LLM 未配或熔断时零崩溃优雅跳过），并同步接入 `CaretakerService` `ai_warmup` 游标回填历史老片。
- **分盘防风控自动发现**：`server/app.py` 后台守护循环仅对 `provider='local' AND is_cloud_mount=0` 的在线本地物理库按目录 `mtime` 差量每 10 分钟增量发现（支持按库 `auto_scan_interval_sec` 调整或关闭）；`is_cloud_mount=1` / `.strm` 严禁高频轮询，新增 `POST /api/v1/libraries/{library_key}/notify`（`admin` 或 `api`/`curate` 令牌，支持 `subpath` 精准触发与路径穿越拦截）。
- **管家战报整合与集成验收**：每日新片飞轮统计自动并入 `GET /api/v1/caretaker/digest`；新增非 Mock 集成测试 `tests/test_auto_ingest_pipeline.py`（4 组端到端用例覆盖四棒全链路、网盘防风控、策略/重启续跑/LLM 熔断与可选整理）并同步导出 `packages/api-schema/openapi-v1.json`。

### Fixed & Added (M3.5.1 · M0–M3.5 全量代码审计整改与 M4 契约封板)
- **P0 阻断清零（9/9）**：
  - `P0-1`：`server/config.py` + `server/app.py` 挂载受控 `CORSMiddleware`（`tauri://localhost`、`http(s)://tauri.localhost`、`localhost:5173/1420` + `AVERA_CORS_ORIGINS`）。
  - `P0-2`：`server/media/signing.py` 实现 `signed_image_url(86400s, bucket=21600s)` 与 `signed_stream_url(43200s, bucket=3600s)`。
  - `P0-3`：新增 `server/media/image_proxy.py`，实现 `public_image_url()`、`/api/v1/media/asset`、`/api/v1/media/proxy` 与 `/img` 兼容代理（含 SSRF 拦截、源站防盗链 Referer、512 MiB 有界缓存与二进制媒体路由 HMAC 免 Header 放行）。
  - `P0-4`：`server/api/v1/router.py` `BackupImportPayload`、`server/compat/router.py` 与 `apps/web/app.js` 完整透传全部 11 类用户资产表。
  - `P0-5`：`POST /api/v1/user/history` 接收 `local_date`/`local_hour`/`src` 并同步调用 `add_play_sample()`。
  - `P0-6`：`server/domains/preferences_qr.py` 动态读取 `packages/design-tokens/tokens.json` 八大主题，补齐 `series`/`year`/`release_date` 与独立 `still_columns`。
  - `P0-7`：`server/ai/shorts.py`、`m3_router.py`、`m35_compat.py` 统一秒/毫秒契约、默认严格过滤离线与网盘库并接入自由池筛选与可播签名流。
  - `P0-8`：`server/caretaker/service.py` 与 `server/ai/search_and_curate.py` 真实接线 `subtitle_backfill`、`metadata_enrich`、`cover_polish`（`smart_crop_poster` v3 落盘）及默认多源演员雷达抓取（`source_channel='actor_radar'`、`inserted_new`）。
  - `P0-9`：新增三维搜片 `drop_chips` + `/api/v1/search/recommendations`、`/api/v1/ai/plot-tags` + `/scenes`、`/api/v1/ai/vision/{status,backfill}` + `/ai/stills/similar`、`/api/v1/ai/chapters` + `/backfill`、`/api/v1/llm/profiles`、`/api/v1/radar/state`，并修复 `storage/clean`、`highlights/snap`、`stills/like`、`actors`/`facets` 4 处参数兼容。
- **P1 高危修复（11/11）与 P2 加固（4/4）**：
  - `P1-1` `merge_actor_duplicates` 合并 `item_actors`、刷新 `catalog_fts` 并归并 `actor_favorites`/`actor_gallery`/`actor_photos`/`radar_follows`；`P1-2` 补齐 `legacy_v1` 翻译缓存命中与旧分面 ID 反查名称；`P1-3` LLM HTTP 400 自动剥离 `thinking` 重试且回填配额按去重 `canonical_key` 计数；`P1-4` 字幕 URL SSRF 拦截、硬字幕自动标 `analysis_only=1`、上传同步写入 `subtitle_item`、批量自动任务异步线程+真取消；`P1-5` `trusted_proxies` IP 识别、过期登录失败计数重置、`mcp:read`/`userscript` 范围令牌最小权限；`P1-6` `check-batch` 补齐统一 `marks`；`P1-7` 补齐 `/api/v1/*` 20+ 条字幕/投屏/搜索/签名媒体端点及 `/api/user/*` 预告片与 AI 薄转发；`P1-8` 列表卡片按 `cover_override > meta_override.cover > poster_path > temp_cover` 签发并带缓存破坏戳；`P1-9` 同步 `docs/ai-context/*` 与 OpenAPI 契约；`P1-10` 预告片代理 HMAC 签名闭环；`P1-11` `suggest()` 返回真实 `actors.id`/`gender`/`image` 与 `alias`，鸿蒙兼容层补齐 `libraries[].count`、`image_token`、`reason_kind` 与按库分栏 `rows`。
  - `P2-1` `query_builder` 与 `suggest()` 版本戳内存快照缓存；`P2-2` `crash-reports.log` 5 MiB 轮转；`P2-3` `tools/gen_tokens.py` 六位 Hex 校验；`P2-4` `tools/regress_api.py` 匿名无头图片/视频流与零裸路径端到端回归；封板补修 `vision.py` `start_vision_backfill` 改调 `index_item_stills`（单测断言 `errors==0`）、`find_similar_stills` 改用 `unpack_embedding(blob)` 解析二进制 float32 向量并移除 `LIMIT 300`、`deploy/compose.standalone.yml` 补齐 `AVERA_PLUGINS_DIR=/plugins` 与可选注释 Watchtower 模板并归档 `docs/archive/AUDIT_M0_M35_REMEDIATION.md`；新增 `tests/test_m351_audit_remediation.py`。

## [0.3.5-m3.5] - 2026-12-09 19:56

> 影响前序版本：① `user.db` 自动由 v2 升级至 v3（升级前由 `DatabaseManager` 自动触发强制热快照备份），新增 `meta_override.wide`、`cover_override.wide` 及 `self_facets`、`banner_ok`、`img_dims`、`name_pinyin`、`subtitle_queue`、`subtitle_auto_tasks`、`qr_login_sessions`、`user_preferences` 表；② `/api/v1/catalog/items` 切换至统一跨库查询引擎 `server/domains/query_builder.py`（支持多库 AND、分面/虚拟分面、别名/拼音展开、完整筛选维度与 `collection`/`watchlater`/`myrating`/`state` 跨库过滤，返回字段保持向后兼容）；③ 旧仓兼容层 `/api/user/*` 扩展至覆盖 `amane-hap` 全部 133 个公开端点（含免登录 `/api/user/ping`、`?ct=` 只读投屏令牌校验及 `catalog_items.id` 优先于 `legacy_metadata_id` 的双 ID 防冲突修复），所有直链播放/字幕/投屏流继续严守禁止 URL `?token=` 红线，一律使用短时效 HMAC 签名；④ 在线字幕工作台与演员主动巡检分别直接融进 `server/ai/subtitles.py` 与 `server/ai/search_and_curate.py`（零重复平行模块），并预置默认启用的 `xunlei` 与 `javzimu` 字幕源。

### Added (M3.5 · 旧仓验证功能无损融合收口与鸿蒙直连兼容)
- **M3.5a 统一筛选、分面、演员、合集与影片关联 (`server/domains/query_builder.py`, `server/domains/discovery.py`)**:
  - 统一跨库查询构建器 `UnifiedQueryBuilder`：原样继承并升级旧仓多库 AND（`libs`）、分面与虚拟分面（`facet_kind`/`facet_name` + `override_keys_for`）、别名/拼音展开、`mosaic`/`ctype`/`sub`/`multi`/`year_*`/`min_score`/`cast_age_*`/`female_n`/`male_n`/`cast_*`、跨库 `collection`/`watchlater`/`myrating`/`state` 过滤与全部排序及 Top-20 联动分面建议。
  - 完整分面墙、分面媒体列表、共现标签、`series/by-tags`、收藏/评分/隐藏、以及虚拟分面创建/重命名/删除（顺带修复旧仓 `rename` 未同步 `self_facets` 及虚拟分面列表缩进 Bug）。
  - 完整演员套件（列表/详情/收藏/隐藏/手动写真库上传与管理/剧照/系列/合作演员/`item/cast`）、影片关联（`similar` 精确 `40/12/3/6/2` 权重、`siblings` 修复读取真实 `scores_json`、`facets`、`meta_override` 自动加锁）、静态自定义片单（含收藏联动与取消收藏级联）、稍后再看、评分、`DELETE /history/{id}`、每日推荐配置（兼容 `GET/PUT/POST`）、精选横幅与首页自由组合池（`plib/ptag/pactor/pyear_*/pmin_score/pstate`）。
- **M3.5b 亮点、批注、剧照、封面与融合在线字幕工作台 (`server/domains/media_experience.py`, `server/ai/subtitle_providers.py`, `server/ai/subtitles.py`)**:
  - 继承旧仓 `score_image_frame`（`0.45*skin + 0.25*sharp + 0.20*light + 0.10*busy`）截帧评分与片段亮点、预览雪碧图（`?v=3` 版本契约 + 网盘库防风控守卫）与临时封面设置。
  - 时间轴批注与个人影评 CRUD、剧照扭蛋与剧照点赞、单图/16:9 模糊宽图 `build_wide_jpeg`/`cover-any`/动态拼图 `build_animated_gif`。
  - 多版本短时效 HMAC 签名流列表（`streams`）、默认版本记忆（`stream-choice`）与播放缓存登记（`playcache`），全程严禁 `?token=`。
  - 可插拔在线字幕源引擎（`SubtitleProviderRegistry` 预置并默认开启 `xunlei` 迅雷 + `javzimu` 含验证码会话流），完整融合进 `SubtitlePlotService`（精准匹配置信度、10 段内容质量分、搜索/预览/保存/偏移微调/上传/一键自动匹配/批量队列/版本管理/健康监测与一键同步清理）。
- **M3.5c 搜索智能、14 报表观影统计、天梯榜、存储治理、投屏、巡检与 M4 强依赖 (`server/domains/search_stats_tier.py`, `server/domains/preferences_qr.py`)**:
  - 搜索智能：本地 TSV 字典（拼音/别名/繁简）、拼音索引重建、三层联想 `suggest`、搜索历史/同义别名/零结果追踪（自动过滤番号类查询）与名称存在性校验。
  - 完整 14 报表观影统计引擎（`STATS_VERSION=2`）：严格过滤 `<0.5s` 重复、`>1800s` 跳转与 `<=0` 倒带，覆盖总览/趋势/时段/热度/日历/年度总结/Top 榜/标签体检/弃看率/弃看曲线/闲置片/漏斗/品味冲突、测试数据注入与安全清除保护。
  - 天梯榜引擎（`TIER_VERSION=1`）：5 档槽位（`夯/顶级/人上人/NPC/拉完了`）+ 自动评语、选定当前榜与快照管理；6 类存储占比盘点与清理（保护数据库与写真防误删 409）；投屏令牌 CRUD + `?ct=` 只读白名单放行；崩溃日志上报与只读更新清单；Caretaker 夜间窗口自动触发 `poll_followed_actors()` 演员新片巡检。
  - **M4 强依赖**：`GET/PUT /api/v1/user/preferences`（云端跨端偏好，默认片库卡片字段 `["number","title","actors"]`）与移动端短码扫码登录（`POST /api/v1/auth/qr/create` → `approve` → 一次性 `poll`）；`server/api/v1/m35_router.py` 与 `server/compat/m35_compat.py` 薄路由挂载；新增 `tests/test_m35_domains_and_compat.py` 与 `tools/regress_api.py` 48 项 M3.5 只读回归。

## [0.3.0-m3] - 2026-12-09 19:25

> 影响前序版本：① `user.db` 自动由 v1 升级至 v2（升级前自动触发 M1 强制热快照保护），新增片库自治管家、SLA 看门狗、本地文件规范整理台账、智能/片段片单、磁力/ED2K 嗅探与插件注册表；② 修复无结果刮削分诊文案误判（只要有健康源完成正常检索未命中即准确归为「主流数据库暂未收录」，不再误报为「全部源被风控拦截」，且未学习前后缀规则时不再误提示「已记录前缀」）；③ `sanitize_diagnostics()` 加固对带连字符 `sk-...` 密钥与 `token=/password=` 键值对的脱敏，并对管家故障人话说明字段同步脱敏；④ `/api/v1/auth/tokens` 兼容 `read`/`curate`/`admin` 与 `mcp:read`/`mcp:curate`/`mcp:admin` 双口径作用域并在原生 MCP 端点严格执行三档 RBAC 与高危操作两阶段 Dry-Run 门禁；⑤ 红队收口：FastAPI `lifespan` 接入真后台 SLA 看门狗循环与去重 `on_caretaker_alert` 真实 `httpx.post` Webhook 推送；彻底废除 `vision.py` 随机 `hash()` 假向量，接入可选外挂多模态 ML 容器（Immich ML / OpenAI-compatible `/v1/embeddings`）并确保无 ML 降级时无关空壳片 0 分零误召回；插件卡片按 `config_schema` 动态生成配置表单并补齐 `local_delete` / `favorite_ingest` 外部插件样板；补齐主动按需磁力嗅探 `sniff_for_item()` 与油猴多页温和翻页导入及详情页直达 AVera；⑥ 网盘挂载与播片全链路防风控加固（继承旧仓 CD2/115 经验）：新增媒体库级 `is_cloud_mount` 自动识别与一键切换，网盘库彻底禁用后台 `ffmpeg` 内嵌字幕提取/原图预热/批量目录整理与高频字幕扫描，`.strm` 播片直走 302 重定向，CD2/Rclone 网盘播片自动经由 4 MiB 对齐单飞落盘块缓存（`CloudBlockCache`，带 LRU 上限自动清理与头部 `moov` 保护）吸收高频 Range seek，非 MP4 封装流限制探测上限并自动取消同一影片旧拖拽流；⑦ **M3.5 前全仓 18 项深度审计清零**：会话列表不再回传明文 `session_id`（仅返回 12 位 `session_ref` 并禁止短前缀误杀）；元数据手工覆盖与高危插件动作（如 `local_delete`）收紧为管理员专属，缩略图接口增加本地根目录白名单+图片后缀校验防任意文件读取；修复 `subtitles.py` 调用 `chat_complete` 签名与返回键错配、不再静默吞熔断错误并将 `plot_split` 纳入 `backfill` 限额池；永久禁止将 `-C` 中字后缀误判为 `CD3`；补齐 Docker 镜像 `tzdata`/`apps/userscript`/`plugins-examples`/`AVERA_PLUGINS_DIR`/`[vision]`；以旧仓 `logic.py:4316` 每日推荐为底本有机融合双维口味（日期固定种子+已看排除+`explore_ratio`+`banner_ok`），并清除三维搜/刷一刷/视觉频道/管家四处万级库硬截断 `LIMIT`；反差盲盒补 128KB 头探真实宽高比并禁止单图自配对；CSRF `Origin` 改精确 `netloc` 比对且 `POST /mcp` Cookie 路径补 CSRF 校验；便携备份补齐天梯/批注/影评/截帧/AI 章节/智能与片段片单/追更/人工锁、选择性 `replace` 不误清未勾选项、回滚不覆盖快照槽、大集合 `IN` 按 500 条分批；支持远程 HTTP 封面缓存与无本地盘 Emby 302 流回放并移除 `user_id=1` 硬编码；后台循环接入 7 大自治任务按周期/时间窗自动调度与每日定时热备+清理；ASS/SSA 按 `[Events] Format:` 动态解列；媒体播片/洗版/整理全热路径接入 `probe_path()` 区分 `ENOTCONN(503)` 与 `ENOENT(404)`，本地扫库按父目录缓存 `os.scandir` 杜绝网盘 `O(N^2)` 枚举；启动开头补 `PRAGMA quick_check` 断电损坏拦截；补齐旧评去重、译后刷 FTS5、清理旧演员关联、兼容层 `marks`/真每日推荐/`client_ts` 与 MCP 详情 `sources`/`completeness` 及番号归一化（M3.5 在线字幕工作台与演员主动巡检规划直接融进 `subtitles.py` 与 `search_and_curate.py`）。

### Added (M3 · 全场景 AI 体验、文件整理、自治管家与开放生态)
- **Full-Scenario AI Experience (`server/ai/`)**:
  - `palette.py`: `<3ms` Pillow `FASTOCTREE` + OKLCH 4-color Dynamic Ambient Glass extractor (`dominant`, `secondary`, `muted_bg`, `glow`, WCAG `on_dominant`) with `media_palettes` caching.
  - `subtitles.py`: 3-tier subtitle cascade (non-recursive `os.scandir` local sidecars safe on CD2 FUSE, AVera cache, MKV/MP4 soft-sub extraction), inherited legacy BOM/UTF-16/UTF-8/scored GBK+Big5+Shift-JIS decoder (`decode_subtitle_bytes`), `analysis_only` hardsub guard, 60-tag controlled `plot_tags` seed & `>= 3`-film auto-promotion, `<30`-line `no_plot` 0-token gate, `#line` compressed chapter splitter, and lazy Visual Light-Novel Story Mode (`story_scripts`).
  - `shorts.py`: Invisible 4-tier backend wave warming (`Heat 1..4`, strictly `show_heat_ui: False`), adaptive `skip_fast`/`like` feedback (`shorts_feedback`), inline subtitle `cues` with hardsub suppression.
  - `vision.py`: Still visual embedding & near-duplicate filtering (`still_embeddings`/`still_attrs`), 14 preset Visual Channels + custom channel creation/query, Living Actor Universe (`actor_universe` with career span, co-stars, wardrobe hiding `<2`-item groups), and aspect-paired `{front, back}` Dual-Side Contrast Blindbox.
  - `search_and_curate.py`: 3D Hybrid Smart Search (natural language parser + structured filters + FTS5/plot chapter jump + visual RRF), Dual-Axis Taste Profile (`Plot × Visual`), Dynamic Smart Collections, Moment Playlists, and Multi-Source Actor Radar with multi-factor compilation denoising & folding.
- **Post-Scrape Local File Organizer (`server/scraper/organizer.py` · `DESIGN_DATA_SCRAPER.md §12`)**:
  - Strict default-OFF per-library master switch (`organize_policies.enabled = 0`), blocking `:ro` read-only mounts, `.strm`/remote libraries, and `MOUNT_UNAVAILABLE` paths.
  - Factory naming presets (`flat_number`, `actor_hierarchy`, `custom`), `{actor_dir}` rules (`未知演员` / `多人合演`), mandatory `{version_suffix}` & `{disc_part}` preservation (zero overwrites), cross-platform sanitization & UTF-8 byte-length segment truncation (`<= 180 bytes`).
  - Lockstep companion subtitle relocation, optional Kodi `.nfo` & cover writeback, ultra-safe residual empty/ad-junk-only directory cleanup, `move` (same-volume atomic `os.replace()` / cross-volume verified copy+swap), strict same-volume `hardlink` (refuses silent downgrade), `copy`/`symlink`, forced Dry-Run preview, anti-churn skip, atomic DB path sync, and one-click batch undo via `organize_ledger`.
- **Library Caretaker & 4-State SLA Watchdog (`server/caretaker/service.py`)**:
  - 7 built-in autonomous services (`subtitle_backfill`, `metadata_enrich`, `cover_polish`, `actor_dedupe` + reversible `merge_actor_duplicates`, `quality_scan`, `ai_warmup`, and default-OFF `file_organizer`), external script heartbeat intake, 4-state SLA watchdog (`healthy`/`degraded`/`needs_attention`/`stalled`), deduplicated incidents, secret-stripped MCP diagnostic bundles, and calm Digest Card.
- **Multi-Source Subscription Pool, Tombstone Ledger & Sniffer (`server/ingest/`)**:
  - Physically isolated 5-channel `subscription_pool_items`, multi-number post splitting in text order, title+body keyword blocklist, real-time 4-state inventory diff (`new`/`upgrade_available`/`owned_sufficient`/`tombstoned`), permanent `tombstone_ledger` + restore, auto-fulfillment inheriting `ingest_note` into `catalog_comments`, Swipe Triage (`want`/`tombstone`/`defer`), Magnet/ED2K light sniffer (rejecting `<50MB`/`.exe` spam & filename mismatch, skipping unreleased films), and standard Wanted RSS XML (`/api/v1/ingest/wanted.xml`).
- **Six-Slot Plugin Engine, External Starter Plugins, Native MCP Server & Tampermonkey Companion**:
  - `server/plugins/manager.py`: 6-slot loader (`sources`, `scrapers`, `enrichers`, `actions`, `automations`, `themes_widgets`) with manifest validation, strict fault isolation, hot reload, lifecycle events, and MIT starter plugins `plugins-examples/ok_rating/` (migrating legacy `self` `ok_rating` externally) & `plugins-examples/caretaker_notify/`.
  - `server/mcp/`: Native AVera MCP Server (Streamable HTTP `POST /mcp` + stdio `python -m server.mcp`), all 13 tools across 3-tier scoped RBAC (`read`/`curate`/`admin`) with mandatory two-phase `dry_run=true` confirmation for `update_scraper_config`.
  - `apps/userscript/avera-companion.user.js`: Tampermonkey companion for JavDB & JavBus (real-time owned/upgrade/tombstone badges, one-click pool enqueue, zero-risk JavDB list batch import).
  - Web Console M3 panels (`自治管家` incl. Organizer, `订阅池与滑卡`, `AI 策展`, `插件与 MCP`), comprehensive M3 test suite (`tests/test_m3_ai_caretaker_eco.py`), and expanded Layer-1 read-only regression (`tools/regress_api.py`).

## [0.2.0-m2] - 2026-12-09 18:02

> 影响前序版本：① 修复 Web 播片 Remux 中 `ffmpeg stderr=PIPE` 管道阻塞死锁高危隐患（改为 `stderr=DEVNULL`）；② 重构洗版回收站为**源媒体库同卷 `.avera_recycle/` 毫秒原子移动**（`os.replace` 杜绝跨盘拖爆 SSD、`LocalDirProvider` 自动跳过 `.avera_recycle/`），并在 `:ro` 只读挂载下捕获 `EROFS/EACCES` 返回人话指引与一键导出待删清单（`GET /api/v1/quality/redundant/export`）；③ 升级裁图至 **v3（OpenCV YuNet 227KB MIT 神经人脸检测器 + 零依赖兜底）**，22/22 实测封面人脸 100% 精准居中；④ 刮削源扩展至 17 路多源矩阵，补齐红队收口三项修复（`normalize_iso_date` 严格校验并跳过 `0000-00-00` 占位日期、`LocalDirProvider` 扫盘接入 `AffixLearner` 自动累计命中次数、`recompute_from_cache(persist=True)` 保护已有本地裁图不被远程链接覆盖），并按 `DESIGN_UI_RULES.md §2.1` 上线片库卡片展示标题自定义（默认 `番号 · 翻译标题 · 演员`）。

### Added (M2 · 自研抗脆弱刮削与治理引擎)
- Schema v2 (`server/db/schema.py`): `learned_affix_rules`, `scrape_triage_inbox`, `scraper_source_health`, `rule_pack_versions`, `recycle_bin_records` (automatically snapshotted before upgrade by M1 `DatabaseManager`).
- Hot-reloadable scraper rule packs (`server/scraper/rule_packs.py` + `default_rules.json`) with schema validation, version history, and automatic rollback on failure.
- Affix self-learning parser (`server/scraper/affix_learner.py`): learns unknown download-site ad prefixes/suffixes on user correction and reapplies them automatically.
- Declarative Tier 0/1/2 Field Registry (`field_registry.py`), per-source exponential-backoff Circuit Breaker (`circuit_breaker.py`), extensible adapters (`r18dev`, `javbus`, `javdb`, brand-routed `giga`, `metatube`), and 6-stage Canonical Normalizer (`normalizer.py` + `cropper.py` face/subject-aware smart poster cropping, actor canonicalization, tag denoising & synonym merging).
- Scrape Triage Inbox (`triage.py`) with Actionable Fix Quadruple, 3-second manual fix + affix learning, non-standard archiving, and secret-stripped diagnostic bundle export.
- Unified LLM Core (`server/ai/llm_core.py`) enforcing all 7 hard fuses (dual-pool daily budget, `thinking: disabled` + `max_tokens<=2048`, 401/402/403 strike-1 trip & 3-strike breaker, per-item idempotency, 25k input cap, serial concurrency=1, transparent `llm_usage_log` + emergency pause) + Metadata Backfill Translator (`translator.py`) inheriting legacy kana-density thresholds, anti-repetition Sakura retry prompt, and permanent `sha256` cache.
- Multi-source on-demand trailer streaming proxy (`trailers.py`) prioritizing non-geo-blocked sources over DMM, hidden by default (`trailers.enabled=false`).
- Smart Quality Upgrade & Multi-Version Manager (`quality.py`): deterministic quality ladder (cracked/uncensored > Chinese sub > 4K/high-res), multi-disc `CD1/CD2` protection, explicit confirmation guard, and recoverable recycle bin with one-click restore.
- M2 REST endpoints (`server/api/v1/m2_router.py`) and product-grade Web Console panels (`刮削与纠偏` & `洗版与补译`).

## [0.1.0-m1] - 2026-12-09 17:02

> 影响前序版本：Web 控制台四个标签页全部按真实 NAS/单机场景重构，并替换顶栏与浏览器图标为旧仓原版 `1024×1024` 3D 蔷薇丝带 `A` 图标——①「从旧版搬家」对齐真实双目录（`amane/data` + `amane-user/data`）与三步解锁向导；②「片库与接入」改为右上角展开式动态表单（切 Emby/Jellyfin 自动露出 API 密钥与用户名）+ 标准海报卡片；③「网络与路径」改为 4 张独立通道卡片（含第 3 通道特定锁区站点）+ 各自测通 + 可选路径对照表；④「备份与清理」新增服务器热备列表、浏览器直接下载/上传恢复、一键撤销恢复与中文清理摘要。

### Added (Engineering Governance & UI Rules Alignment)
- FUSE / SMB / CloudDrive2 mount-safe filesystem probe (`server/providers/fs_probe.py`): distinguishes confirmed `ENOENT` from transient `ENOTCONN`/`EIO`/`ESTALE` disconnects so cloud-mount hiccups never falsely mark library items offline.
- Unified server-side `compute_marks()` (`无码 > 破解 > 流出 > 中字 > 4K`) across `/api/v1/catalog/*` and `/api/user/*`, paired with a single shared Web `renderMarkBadges` / `renderFilmCard` component (`apps/web/app.js`).
- Governance CLI suite: `tools/parallel_lock.py` (cross-worktree shared atomic lock with token verify), `tools/device_gate.py` (fail-safe cross-session device gate), `tools/regress_api.py` (Layer-1 graded read-only smoke), `tools/cleanup_local.py` (dry-run local cache cleanup).
- Living developer context indexes under `docs/ai-context/` (`MODULE_MAP.md` with film-page registry, `API_CONTRACTS.md`, `ARCHITECTURE_DECISIONS.md`, `CURRENT_STATE.md`).

### Added (M0 · 创世建制)
- Monorepo foundation: `LICENSE` (MIT), `.gitignore`, `VERSION`, `pyproject.toml`, `deploy/` (`Dockerfile`, `compose.dev-sandbox.yml` on `:8780` with `:ro` mounts, `compose.standalone.yml`).
- Visual single source of truth `packages/design-tokens/tokens.json` distilled from legacy `Theme.ets` + `EdgeLight.ets`, with `tools/gen_tokens.py` generating `tokens.css`, `ThemeTokens.ets`, and `avera_tokens.dart` (+ `--check` CI gate).
- Engineering gates: `tools/check_secrets.py` + `pre-push` hook installer, `tools/check_version.py` (enforcing §5.3 plain-language `CHANGELOG.user.md`), `tools/check_frozen.py` + `tools/frozen_manifest.json`, `.github/workflows/ci.yml`.
- API contract & Golden regression baseline under `packages/api-schema/`.

### Added (M1 · 双库大脑、三源底座与无痛迁移)
- `server/` unified FastAPI + Uvicorn backend with hot/cold directory decoupling (`/data/db` vs `/data/assets`), 4-channel split proxy router (`local_direct`, `scraper_proxy`, `site_proxy`, `ai_proxy`) with per-channel connectivity tests, and cross-environment `PathMapper`.
- Dual WAL SQLite architecture (`catalog.db` + `user.db`, `busy_timeout=10000`) keyed by `canonical_key` with multi-version `catalog_sources`, `user_id DEFAULT 1` reservation on all user tables, FTS5 search index, and CJK/pinyin/alias dictionaries inherited from legacy `amane-user/data/`.
- Three read-only media providers: `LocalDir/NFO/STRM` (with `.strm` zero-ffprobe risk guard, multi-part `CD1/CD2` merging, offline ghost retention), `Emby/Jellyfin` bridge, and `LegacyAmane` (`amane.db` WAL/immutable-safe reader).
- Security base: Session Cookie (`HttpOnly` + `SameSite=Strict`) + CSRF/Origin checks, `admin`/`viewer` RBAC, IP 5-fail 15-min `429` lockout, device session management & revocation, short-lived read-only HMAC signed media URLs, write-only masked secrets, and zero `?token=` query auth.
- Derived asset version contract (§4.5): multi-level WebP thumbnail pipeline (`thumb_sm`/`thumb_md`/`orig`) bound to `THUMB_ASSET_VERSION` (`?v=1` + `X-AVera-Asset-Version` + stale version purge + LRU quota) and unified retention pruning across hot backups, `pre_import`, and `pre_upgrade` snapshots.
- Direct Play (`Range`/`206`) & Web Direct Stream Remux (`ffmpeg -c:v copy -c:a aac`).
- Lossless Legacy Amane Migration Engine (`server/db/migrate_v3.py` + `/api/v1/migration/*` + Web Migration Wizard) supporting Step 1 Dry-Run, Step 2 Idempotent Full Migration (30+ tables, manual overrides -> `locked_fields`, subtitles/covers/resources, AI assets, `translations.db`, `pending_pick` -> subscription pool/tombstone ledger), and Step 3 repeatable `--incremental` catch-up.
- Automatic SQLite Online Backup hot snapshots, portable `canonical_key` export/import/rollback, and mandatory pre-upgrade schema snapshots with automatic rollback on failure.
- `/api/v1/*` API surface, `/api/user/*` compatibility layer, obsidian-glass Web Migration & Sandbox Console (`apps/web/`), and live `:8780` sandbox smoke runner (`tools/smoke_sandbox.py`).
