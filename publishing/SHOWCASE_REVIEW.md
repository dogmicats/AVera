# AVera 展示升级 · 内容核对与功能导览拍摄提案

**前四批十二支已接入功能导览。** [联合筛选](../showcase/features.html#advanced-filters)、[多版本](../showcase/features.html#wait)和[对白跳播](../showcase/features.html#dialogue)均可点播。第二批补上[接入目录](../showcase/features.html#import)、[先加番号](../showcase/features.html#add-number)和[只补发行日期](../showcase/features.html#refresh-fields)。第三批展示[旧作补全](../showcase/features.html#follow)、[系列订阅](../showcase/features.html#series-follow)和[整段导入](../showcase/features.html#paste-numbers)。第四批展示[等待目标版](../showcase/features.html#wait-version)、[链接收藏](../showcase/features.html#downloads)和[整理预览](../showcase/features.html#maintenance)。完整计划按官网 17 节编排，每节一支主片，另有 63 支按具体问题选看的短片。

[完整分镜 · 80 支 / 269 镜](FEATURE_STORYBOARDS.md#contents) · [新旧功能核对](FEATURE_STORYBOARDS.md#changes) · [按素材排拍摄](FEATURE_STORYBOARDS.md#schedule) · [各节怎么放](#treatments) · [试拍](#scripts) · [画面与验收](#craft) · [本地官网](../showcase/index.html)

**范围**　上一轮制作了首页和 README 的视频入口。README 原有长文已经恢复，只校准了过时细节。本次补全导览分镜和取景依据，同步更新[功能导览](../showcase/features.html)里的文字、按钮名和入口。首页、README、长短片与现有导览布局均沿用原版。下面保留前一轮网站核对记录，最新的分镜、入口及拍摄前提见[分镜册](FEATURE_STORYBOARDS.md)。未拍导览短片，未发布。

## 读者打开三处入口时分别想知道什么

- **README** 先看 30 秒，再判断自己的老库能否搬过来，常用的题材有没有专门支持，哪些功能需要模型。
- **首页** 让访客跟着一个晚上找到想看的那部。横幅下给出完整影片，卡片负责把感兴趣的人带到具体用法。
- **功能导览** 回答「我照着点一遍，能得到什么？」。只有画面发生了有意义的变化才值得拍视频。设置项、个人数据去向和安装命令应始终能停下来读、复制和查找。

## 对照旧材料查出的变化

| 旧入口和问题 | 现在应展示的内容 | 核对位置 |
| --- | --- | --- |
| README 增加视频后要保留原有长文 | 片头增加 30 秒入口，保留对照表、章节顺序与实拍。按钮名称、筛选条件和功能边界按当前入口小幅修正 | [片源与版本](../showcase/features.html#wait) · [迁移向导](../apps/web/src/components/admin/MigrationWizardPanel.tsx) |
| 旧短片与已确认长片的演员、拆解页和片单样本不同 | 沿用长片同一作品、同一套章节和原片时间，展示造型和桥段的真实交集。不把示例命中数当宣传句 | [筛选页](../apps/web/src/pages/AdvancedFilterPage.tsx) · [宣传片取景](ART.md) |
| 「更多筛选 → 保存为分组」仍被写成统一路径 | 高级筛选支持包含、排除视觉造型和剧情桥段。能自动更新的条件可存动态片单，涉及个人打卡等记录时按界面提示私密保存 | [高级筛选 · 第 1254 行](../apps/web/src/pages/AdvancedFilterPage.tsx) · [片单保存 · 第 1670 行](../apps/web/src/pages/AdvancedFilterPage.tsx) |
| 多个页面沿用「订阅池」「待审池」和旧分组叫法 | 侧栏分别提供订阅雷达、我的片单、视觉画廊和故事书架。「片库挑选」看待选作品，视觉频道收图，片单收作品 | [导航 · 第 63 行](../apps/web/src/components/layout/AppShell.tsx) |
| 衣橱只介绍穿搭，剧情只有章节和台词 | 还可以从外观、状态出发找同款。剧情桥段能跨作品找类似情节，章节和台词把人带回具体时间 | [人设衣橱 · 第 119 行](../apps/web/src/pages/ActorDetailPage.tsx) · [同款入口 · 第 257 行](../apps/web/src/pages/ActorDetailPage.tsx) |
| 每日推荐只提按喜好选片，刷一刷只说本地片段 | 今日片单可看组合、加入候选或保存。刷一刷已有长片高光、国产小片、短剧连刷，按模式调整片源和范围 | [今日片单 · 第 117 行](../apps/web/src/components/home/DailyCuratedDecks.tsx) · [三种模式 · 第 205 行](../apps/web/src/pages/ShortsPage.tsx) |
| 全库搜索还要求先选「关键词」或「按描述找」 | 直接在全库搜索输入。关键词、可移除的条件、补充的剧情与剧照结果按实屏说明，单独说明外部 AI 的触发条件 | [搜索框与结果 · 第 729 行](../apps/web/src/components/overlays/GlobalOverlays.tsx) |
| 视觉小说只教「单章换视角」，首章试读和主页长介绍绑在一起 | 故事书架、整本书、交织叙事与其他文风、原片插图应分清。保留已有《十日之约》首章和三个可播放的落点，和宣传片里的《未接来电》分开 | [文风选项 · 第 5 行](../apps/web/src/components/StoryReadings.tsx) · [阅读器 · 第 1358 行](../apps/web/src/pages/StoryModePage.tsx) |
| 个人记录缺打卡与报告，部分说明仍写「我的 → 片单 → 智能片单」 | 补足打卡、个人记录和报告预览，按「我的 → 片单」核对。区分助手查询、整理与管理权限，插件另授权 | [报告预览](../apps/web/src/components/mine/ShareableReportCardModal.tsx) · [MCP](../showcase/features.html#mcp) |
| 部分发布配套文档还称自有代码为 MIT，站点检查又误报许可不一致 | 跟随根 LICENSE，保留第三方原许可。发布页的转义文本解码后与根文件完全相同，应按读者看到的原文核对 | [根许可](../LICENSE) · [发布页](../showcase/release.html#license) · [站点检查](check.py) |
| 旧说明没有区分「影片资料」和「预告片入口」 | 已有预告片地址的作品，还需要管理员开启详情页在线试播。入口默认隐藏，播放取决于外部来源 | [开关 · 第 187 行](../apps/web/src/components/admin/ScraperCenterPanel.tsx) · [详情页 · 第 2579 行](../apps/web/src/pages/DetailPage.tsx) |
| 下载任务完成容易被读成片库已识别 | 到达后可选择对应的已挂载片库，按已有记录核对。避免把「任务完成」写成「已入库」 | [到库核对 · 第 210 行](../apps/web/src/components/downloads/ArrivalLibrary.tsx) |
| 帮助页链接回已精简的首页长文，升级描述过度承诺 | 改到功能导览的精确小节。预约、回退按实际部署核对状态，平台实拍与安装包验证分开 | [帮助页](../showcase/help.html#upgrade-fail) · [上手教程](../showcase/guide.html#upgrade) |

**还要区分拍摄日期。** 现有实拍覆盖过多轮界面。沿用的长片里「刷一刷」演示长片之间的切换，早于后来增加的三个频道。旧版静态实拍可以保留作为结果示例，但不应把旧按钮名写成新版操作步骤。截图不能单独证明正式版、跨端或共享库权限已经验收。

## 这次为什么把说明放在影片下面

短片负责让人记住「这部作品能展开，喜欢的造型和桥段还能一起找」。首页完整版保留寻找、犹豫和认出的过程。打开官网后有两个直接入口，首屏按钮播放完整版，影片旁边能切到 30 秒版。首页下方保留五张摄影卡、试读、MCP 及安装入口。需要看操作时，点卡片进入对应导览。

| 本机对照 | 原稿 | 新稿 |
| --- | ---: | ---: |
| README 行数（含视频入口，已恢复原文结构） | 365 | 377 |
| 首页正文字符数，含隐藏板块和试读 | 5,929 | 1,473 |
| 桌面首页高度，1440 × 944 | 4,384 px | 2,389 px |
| 手机首页高度，390 × 844 | 6,213 px | 2,661 px |
| 打开首页后、点播放前请求的 MP4 | 0 | 0 |

高度取本机 Chrome、默认建库卡和收起的试读，窗口尺寸按 CSS 像素计。正文按 main 内文本去除节点首尾空白统计。移动尺寸为浏览器模拟。横幅的播放器和试读使用小图，点击加载对应原图。1366 × 768 与 390 × 844 的首屏均能看见完整播放键。

- README 沿用 12 个命名锚点。30 秒静音动图约 5.8 MB，支持减少动态效果的阅读环境可显示静帧。有声短版为 8.95 MB，本地可直接播放。
- 完整版 230.8 秒，网页文件 49.21 MB。长短片均为 1080p、30 帧、H.264 + AAC。已完整解码，检查音视频起点、时长、画面字幕和文件头。长片保留原剪辑。
- 首页 23 组视窗尺寸覆盖 320 至 1920 像素宽。浏览器检查包含本地文件、项目子路径、首次直接跳章、键盘、播放失败、无脚本、试读三处回跳和旧链接。未远程发布，线上 GitHub 的动图处理和匿名播放仍待发布时验证。

<a name="treatments"></a>
## 现有导览与拍摄位置

官网保留 17 个主题锚点和 47 处可放大实拍。新加的[手动建档](../showcase/features.html#add-number)、[复查想看](../showcase/features.html#wanted-review)和[刷片范围](../showcase/features.html#shorts)都能直接定位。更多界面变动按[18 组新旧入口](FEATURE_STORYBOARDS.md#changes)查找，每组都能跳到具体分镜。

**原位点播。** 保留当前目录、步骤说明与全部深链接。点图放大，点「看操作」播放，关闭后回到原处。选看短片跟着各自的小标题走，同一动作多处用到时只拍一次。参数、权限与风险提示始终能停下来读。

**本地检查**　Chrome 以 1440、390、320 像素宽分别检查。正文没有横向溢出，改动的站内链接可达，实拍可放大并按 Esc 关闭。390 像素宽时整页约 35,331 像素高，主片和选看短片适合按需加载。窄屏为浏览器模拟。

| 现有位置 | 每节主片，点片名看分镜 | 选看编号 | 仍然保留的说明 |
| --- | --- | --- | --- |
| [建库与迁移](../showcase/features.html#import) | [71 先加番号，片源以后再来](FEATURE_STORYBOARDS.md#shot-71) · 14 秒 | [04](FEATURE_STORYBOARDS.md#shot-04) · [05](FEATURE_STORYBOARDS.md#shot-05) · [06](FEATURE_STORYBOARDS.md#shot-06) · [61](FEATURE_STORYBOARDS.md#shot-61) · [78](FEATURE_STORYBOARDS.md#shot-78) | 目录建库演示看 04。NFO 优先级、迁移字段、旧库备份和搭建命令留在原文。 |
| [追更与查缺](../showcase/features.html#follow) | [07 她演过的，我还漏了哪部](FEATURE_STORYBOARDS.md#shot-07) · 14 秒 | [08](FEATURE_STORYBOARDS.md#shot-08) · [09](FEATURE_STORYBOARDS.md#shot-09) · [69](FEATURE_STORYBOARDS.md#shot-69) · [72](FEATURE_STORYBOARDS.md#shot-72) | 演员查全部作品。仅追新作和补齐历史用系列或厂牌。想看复查看 72，涉及投递时先交代默认去向。 |
| [作品与版本](../showcase/features.html#wait) | [01 一部电影，两个版本](FEATURE_STORYBOARDS.md#shot-01) · 9 秒 | [10](FEATURE_STORYBOARDS.md#shot-10) · [11](FEATURE_STORYBOARDS.md#shot-11) · [12](FEATURE_STORYBOARDS.md#shot-12) · [13](FEATURE_STORYBOARDS.md#shot-13) · [14](FEATURE_STORYBOARDS.md#shot-14) · [74](FEATURE_STORYBOARDS.md#shot-74) | 保留同文件判断、目录权限、投递范围和失败处理说明。批量换盘只在预览核对可改项目，已发出的任务不演成能任意撤回。 |
| [字幕与补译](../showcase/features.html#subtitles) | [15 两份都叫中字，留哪份](FEATURE_STORYBOARDS.md#shot-15) · 13 秒 | [16](FEATURE_STORYBOARDS.md#shot-16) · [17](FEATURE_STORYBOARDS.md#shot-17) · [70](FEATURE_STORYBOARDS.md#shot-70) · [77](FEATURE_STORYBOARDS.md#shot-77) | 字幕语言、正文评分、模型费用与外发范围保留对照。来源健康和缺漏提示需能停读。 |
| [演员与人设衣橱](../showcase/features.html#cast) | [19 还有谁也这么穿](FEATURE_STORYBOARDS.md#shot-19) · 13 秒 | [18](FEATURE_STORYBOARDS.md#shot-18) · [20](FEATURE_STORYBOARDS.md#shot-20) · [64](FEATURE_STORYBOARDS.md#shot-64) | 照片墙、履历和账号说明可放大。同一演员跨作品的动作交给短片。 |
| [视觉画廊](../showcase/features.html#similar) | [23 衣服留下，人换一个](FEATURE_STORYBOARDS.md#shot-23) · 14 秒 | [22](FEATURE_STORYBOARDS.md#shot-22) · [24](FEATURE_STORYBOARDS.md#shot-24) | 内置模型与资源要求、个性化排序、暂停记录偏好和最近浏览分别用图文。画廊收图，作品片单见 02。 |
| [剧情章节与桥段](../showcase/features.html#extra) | [26 还想看这种剧情](FEATURE_STORYBOARDS.md#shot-26) · 13 秒 | [25](FEATURE_STORYBOARDS.md#shot-25) | 章节图有时间，详情里的桥段标签跨作品，台词落在一句话上。三种结果分开。 |
| [不同类型的收藏](../showcase/features.html#categories) | [30 一部短剧，一季之内](FEATURE_STORYBOARDS.md#shot-30) · 12 秒 | [27](FEATURE_STORYBOARDS.md#shot-27) · [28](FEATURE_STORYBOARDS.md#shot-28) · [29](FEATURE_STORYBOARDS.md#shot-29) · [76](FEATURE_STORYBOARDS.md#shot-76) | 五张分类卡各配自己的动作。JAV 复用 01、07，其他类型各看一支。 |
| [搜索与高级筛选](../showcase/features.html#choose) | [02 穿搭和剧情一起选](FEATURE_STORYBOARDS.md#shot-02) · 12 秒 | [21](FEATURE_STORYBOARDS.md#shot-21) · [31](FEATURE_STORYBOARDS.md#shot-31) · [32](FEATURE_STORYBOARDS.md#shot-32) · [33](FEATURE_STORYBOARDS.md#shot-33) · [34](FEATURE_STORYBOARDS.md#shot-34) · [63](FEATURE_STORYBOARDS.md#shot-63) · [66](FEATURE_STORYBOARDS.md#shot-66) · [73](FEATURE_STORYBOARDS.md#shot-73) | 保留关键词示例、需要模型的步骤及私密条件。台词检索复用 03。 |
| [推荐、盲选与刷一刷](../showcase/features.html#explore) | [39 滑到喜欢的那部，接着看](FEATURE_STORYBOARDS.md#shot-39) · 12 秒 | [35](FEATURE_STORYBOARDS.md#shot-35) · [36](FEATURE_STORYBOARDS.md#shot-36) · [37](FEATURE_STORYBOARDS.md#shot-37) · [38](FEATURE_STORYBOARDS.md#shot-38) · [40](FEATURE_STORYBOARDS.md#shot-40) · [41](FEATURE_STORYBOARDS.md#shot-41) · [75](FEATURE_STORYBOARDS.md#shot-75) | 保留三个频道的可选范围，推荐理由直达 53，作品候选直达 42。 |
| [今晚候选](../showcase/features.html#tonight) | [42 拿正片比一比](FEATURE_STORYBOARDS.md#shot-42) · 12 秒 | [43](FEATURE_STORYBOARDS.md#shot-43) | 临时比选和持久待看分清。手机按顺序看，电脑并排看。 |
| [播放与跳转](../showcase/features.html#play) | [03 从一句台词到那一秒](FEATURE_STORYBOARDS.md#shot-03) · 9 秒 | [44](FEATURE_STORYBOARDS.md#shot-44) · [45](FEATURE_STORYBOARDS.md#shot-45) · [46](FEATURE_STORYBOARDS.md#shot-46) | 播放入口参见 01。M 静音、Esc 先收抽屉、兼容模式和外部播放留速查，细节随 45、49 复核。 |
| [视觉小说](../showcase/features.html#novel) | [47 把一部片写成一本书](FEATURE_STORYBOARDS.md#shot-47) · 15 秒 | [48](FEATURE_STORYBOARDS.md#shot-48) · [49](FEATURE_STORYBOARDS.md#shot-49) · [68](FEATURE_STORYBOARDS.md#shot-68) · [79](FEATURE_STORYBOARDS.md#shot-79) · [80](FEATURE_STORYBOARDS.md#shot-80) | 《十日之约》插图可直接试播。文风、上一稿和伴读分开讲。三种导出格式留在可查说明里。 |
| [高光、批注与收藏](../showcase/features.html#memory) | [51 只记得自己写过「接电话」](FEATURE_STORYBOARDS.md#shot-51) · 13 秒 | [50](FEATURE_STORYBOARDS.md#shot-50) · [52](FEATURE_STORYBOARDS.md#shot-52) · [62](FEATURE_STORYBOARDS.md#shot-62) · [65](FEATURE_STORYBOARDS.md#shot-65) | 保留不同版本、离线、原文件变化时的提示。 |
| [口味与观影统计](../showcase/features.html#taste) | [53 为什么推荐这部](FEATURE_STORYBOARDS.md#shot-53) · 13 秒 | [54](FEATURE_STORYBOARDS.md#shot-54) | 保留探索比例和报告字段说明。不要用剪辑假装改一次偏好就会立即换一墙片。 |
| [外部助手与插件](../showcase/features.html#mcp) | [55 请助手建一张片单](FEATURE_STORYBOARDS.md#shot-55) · 13 秒 | [56](FEATURE_STORYBOARDS.md#shot-56) · [57](FEATURE_STORYBOARDS.md#shot-57) · [67](FEATURE_STORYBOARDS.md#shot-67) | 保留三档权限表、可复制的接入步骤与插件风险。页面演示不展示凭据。 |
| [快捷键与主题](../showcase/features.html#controls) | [58 手不离键盘，连翻几部](FEATURE_STORYBOARDS.md#shot-58) · 8 秒 | [59](FEATURE_STORYBOARDS.md#shot-59) · [60](FEATURE_STORYBOARDS.md#shot-60) | 保留按键速查、平台差异和配色对照。 |

<a name="scripts"></a>
## 首批试拍与后续取景

1. [02 穿搭和剧情一起选](FEATURE_STORYBOARDS.md#shot-02)。检验观众能不能跟上两个条件、认出同一部作品，并在保存后找到片单。
2. [01 一部电影，两个版本](FEATURE_STORYBOARDS.md#shot-01)。检验一张海报与两份文件的关系能否只靠画面讲清楚。
3. [03 从一句台词到那一秒](FEATURE_STORYBOARDS.md#shot-03)。从命中词跳到播放器原句，核对对白时间与章首的差别。

[已接入的十二支](FEATURE_STORYBOARDS.md#pilots)可按导览入口逐支查看。后续取景从[换人或换场景](FEATURE_STORYBOARDS.md#shot-23)到[跨作品找桥段](FEATURE_STORYBOARDS.md#shot-26)，从[执笔成书](FEATURE_STORYBOARDS.md#shot-47)到[同屏伴读](FEATURE_STORYBOARDS.md#shot-49)。拍摄按[九组素材](FEATURE_STORYBOARDS.md#schedule)集中取景，页面按观众要解决的问题展示。

<a name="craft"></a>
## 画面、交互与可替换性

**先给空间，再看动作。** 开头留一拍完整界面。只在鼠标走到目标、手指落下后推近，保持按钮、条件和结果至少两者同时在场。最后让结果停稳约两秒。沿用官网蔷薇色、原生界面焦点和深色背景。无需新的片头、配音、音乐、翻牌转场或每支都加 Logo。特别小的字放在播放器外，鼠标永远让开正在读的文字。

**手机单独构图。** 桌面保持 16∶9，移动端优先录真实窄屏。若只支持桌面操作，在手机上同框展示入口和结果的局部，提供「查看完整界面」。不把桌面指针伪装成手机触摸，不能把两种客户端拼成一次操作。

**如何放进页面。** 首先显示真实结果帧、时长和「看操作」按钮。点击即播，支持暂停、重看和全屏，切下一支时暂停上一支。默认静音，关闭动态效果时保留静帧与手动播放。失败时回到大图和文字步骤。同一素材在别处只给链接，避免同页重复下载。可先以每支约 1–2 MB 为试片目标，保持文字清晰优先。首页、README 和安装页不加载这些短片。

**让后续更新只动一个镜头。** 以导览锚点命名目录。分别保存原始录屏、动作时间、桌面与竖屏取景、静帧和可读字幕。标出界面版本、演示账号角色、脱敏范围及失效条件。产品改了一处按钮，只重录受影响的起落和点击。导出只包含获准的成品。真实媒体保持只读，演示收藏、评分与片单只写隔离库。

## 试片怎么判断值不值得继续

1. 先用「穿搭和剧情一起选」比较现有静图和拟拍的 12 秒版本。关声音，只看一遍。请第一次使用的人指出点了哪两项、为什么结果变少、下次到哪里打开。能认出同一张海报，也能说清保存的是作品片单，才值得采用这种拍法。
2. 台词片随机停在选版和开播两处，核对作品、字幕和落点。对不上时重录那一段。首尾是不同作品、同一个演员换了片、造型和剧情仅在同库出现，都不能剪成一条因果链。
3. 桌面、手机各走一次点击、暂停、重看和缩放。检查字幕遮挡、深链接、离开视口、禁用脚本与断网回退。用网络记录确认打开页面不会请求所有影片。
4. 建议先交可替换的 1080p 样片和窄屏取景对照。先看动作是否读得懂，再安排后面的取景顺序。眼下不制作导览影片。

**范围说明**　已有视频与页面均属本地预览。展示材料使用范围和线上验收见[上线核对](LAUNCH.md)与[素材记录](ART.md)。本轮核对基于本机实屏、历史实拍与当前代码，未开展新用户试验或跨端正式验收。
