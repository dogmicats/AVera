import { router, promptAction } from '@kit.ArkUI';
import { Store, MODE_LAN, MODE_WAN } from '../common/Store';
import { Theme } from '../common/Theme';
import { Personalize } from '../common/Personalize';
import { setPageFullScreen } from '../common/PageFullscreen';
import { AppConfig } from '../common/AppConfig';
import { AppLog } from '../common/AppLog';
import { refreshAiStatus } from '../common/ChaptersApi';
import { common } from '@kit.AbilityKit';
import { GlassSearchBar, PageTitle, GlassBack } from '../view/GlassKit';
import {
  SettingsAmbientGlow, SettingsChevron, SettingsIconTile, SettingsRowDivider, SettingsSectionTitle
} from '../view/SettingsKit';

interface NavRow {
  key: string;
  icon: Resource;
  label: string;
  desc: string;
  url: string;
  selfOnly: boolean;
  adminOnly?: boolean;
  aiOnly?: boolean;
  needOk?: boolean;
  needCast?: boolean;
  needTools?: boolean;
  action?: string;
  danger?: boolean;
}

interface NavGroup {
  key: string;
  title: string;
  rows: NavRow[];
}

const NAV_KEYWORDS: Record<string, string> = {
  'conn': '服务器 地址 端口 局域网 外网 连接 重连 ping 测速 切服 短码 fuwuqi lianjie',
  'account': '账号 个人资料 昵称 头像 密码 在线设备 踢人 切换账号 退出登录 zhanghao mima shebei',
  'casttoken': '投屏 电视 令牌 口令 只读 画面 touping tp',
  'appearance': '主题 配色 颜色 皮肤 列数 海报 剧照 光效 触感 震动 深色 外观 布局 玻璃 材质 顶栏 标题模板 waiguan zhuti peise lieshu',
  'home': '首页 大图 横幅 banner 推荐 行 排序 显示 抽卡 每轮 张数 列表 shouye datu tuijian chouka',
  'player': '播放 解码 硬解 软解 缓冲 代理 字幕 弹幕 后台 画中画 手势 bofang zimu danmu jiema',
  'shorts': '刷一刷 后台 素材 占用 片段 预取 光晕 shuayishua',
  'preview': '进度条 预览 缩略图 截帧 预生成 清理 磁盘 jindutiao yulan',
  'ai_api': 'AI 大模型 接口 模型 api key base url deepseek openai gemini qwen 服务商 moxing jiekou',
  'ai': 'AI 智能 分析 字幕 剧情 章节 轻小说 补齐 预算 视觉 引擎 找图 zhineng juqing',
  'visual_channels': '剧照 图鉴 视觉 频道 向量 找类似 画风 juzhao tujian shijue pindao',
  'cache': '空间 数据库 缓存 清理 容量 上限 占用 磁盘 图片 删除 清空 释放 kongjian huancun qingli',
  'subtitlemgr': '字幕 中字 外挂 健康检查 搜索队列 置信度 无字幕 下载 zimu',
  'organize': '标签 系列 别名 检索 资料 自定义 整理 ziliao zhengli biaoqian xilie',
  'backup': '备份 导出 导入 迁移 恢复 还原 收藏 评分 历史 beifen daoru daochu',
  'users': '用户 成员 管理员 权限 媒体库 分库 授权 在线 发现 yonghu quanxian guanliyuan',
  'site_rules': '站点 网址 修复 换址 规则 刮削 zhandian wangzhi',
  'web_console': '网页 控制台 刮削 入库 任务 队列 wangye kongzhitai',
  'pending': '待下载 决策 记录 网盘 进度 daixiazai',
  'tools': '管理工具 入库 队列 归档 清理 ruku guanli',
  'update': '检查更新 升级 新版本 安装包 服务端 gengxin shengji',
  'changelog': '更新日志 版本 记录 变化 rizhi banben',
  'about': '关于 版本 设备 开源 许可 guanyu banben',
  'logexport': '日志 导出 txt 排障 反馈 抓日志 诊断 rizhi daochu paizhang'
};

const GROUPS: NavGroup[] = [
  {
    key: 'account_conn', title: '账号与连接', rows: [
      { key: 'conn', icon: $r('sys.symbol.wifi'), label: '服务器与连接', desc: '局域网/外网切换、换服与短码授权', url: 'pages/SettingsConnectionPage', selfOnly: false },
      { key: 'account', icon: $r('sys.symbol.person'), label: '账号与在线设备', desc: '昵称头像、修改密码、在线设备与切号', url: 'pages/AccountProfilePage', selfOnly: false },
      { key: 'casttoken', icon: $r('sys.symbol.swap'), label: '投屏口令', desc: '只读投屏钥匙，12 小时有效', url: 'pages/CastTokenPage', selfOnly: false, needCast: true }
    ]
  },
  {
    key: 'look_play', title: '外观与播放', rows: [
      { key: 'appearance', icon: $r('sys.symbol.paintpalette'), label: '外观与布局', desc: '主题色、列数、标题模板与触感', url: 'pages/SettingsAppearancePage', selfOnly: false },
      { key: 'home', icon: $r('sys.symbol.house'), label: '首页与浏览', desc: '首页分区、推荐取向与抽卡墙设置', url: 'pages/SettingsHomePage', selfOnly: false },
      { key: 'player', icon: $r('sys.symbol.play_circle'), label: '播放与字幕样式', desc: '解码缓冲、外挂字幕、弹幕与后台播放', url: 'pages/PlayerSettingsPage', selfOnly: false },
      { key: 'shorts', icon: $r('sys.symbol.wand_and_stars'), label: '刷一刷', desc: '片段范围、预备策略与背景风格', url: 'pages/ShortsSettingsPage', selfOnly: false },
      { key: 'preview', icon: $r('sys.symbol.film'), label: '进度条预览图', desc: '预览图生成与空间上限', url: 'pages/PreviewSettingsPage', selfOnly: false }
    ]
  },
  {
    key: 'ai_group', title: 'AI 与内容分析', rows: [
      { key: 'ai_api', icon: $r('sys.symbol.wand_and_stars'), label: 'AI 模型与接口', desc: '选择模型服务商、配置密钥与连通测试', url: 'pages/AiApiConfigPage', selfOnly: false, aiOnly: true },
      { key: 'ai', icon: $r('sys.symbol.slider_horizontal_2'), label: '剧情拆解与空闲补齐', desc: '拆解策略、费用上限与画面识别引擎', url: 'pages/SettingsAiPage', selfOnly: false, aiOnly: true },
      { key: 'visual_channels', icon: $r('sys.symbol.rectangle_stack'), label: '视觉画廊频道', desc: '管理画廊主题与自定义风格频道', url: 'pages/VisualChannelsPage', selfOnly: false }
    ]
  },
  {
    key: 'library_admin', title: '片库与管理', rows: [
      { key: 'cache', icon: $r('sys.symbol.externaldrive'), label: '空间占用与缓存', desc: '数据库明细、本机与服务端缓存清理', url: 'pages/CachePage', selfOnly: false },
      { key: 'subtitlemgr', icon: $r('sys.symbol.translate'), label: '字幕管理', desc: '中文字幕体检与批量自动补齐', url: 'pages/SubtitleManagerPage', selfOnly: false },
      { key: 'organize', icon: $r('sys.symbol.folder'), label: '资料整理', desc: '别名、自建标签与系列管理', url: 'pages/OrganizePage', selfOnly: false },
      { key: 'backup', icon: $r('sys.symbol.cloud_and_arrow_up'), label: '数据备份与迁移', desc: '收藏、评分与历史导入导出', url: 'pages/BackupPage', selfOnly: false },
      { key: 'users', icon: $r('sys.symbol.person_2'), label: '用户与权限', desc: '多用户分库授权、能力开关与设备管理', url: 'pages/UserAdminPage', selfOnly: false, adminOnly: true },
      { key: 'site_rules', icon: $r('sys.symbol.swap'), label: '站点网址修复', desc: '站点换址、检查更新和撤回', url: 'pages/SiteRules', selfOnly: false, adminOnly: true },
      { key: 'web_console', icon: $r('sys.symbol.doc_text'), label: '网页控制台', desc: '在内置浏览器打开完整刮削与入库后台', url: 'pages/WebPage', selfOnly: false, adminOnly: true },
      { key: 'pending', icon: $r('sys.symbol.list_bullet_square'), label: '待下载记录', desc: '待下载影片与网盘进度', url: 'pages/PendingHistoryPage', selfOnly: true },
      { key: 'tools', icon: $r('sys.symbol.slider_horizontal_2'), label: '管理工具', desc: '入库任务与整理维护', url: 'pages/ToolsPage', selfOnly: false, needTools: true }
    ]
  },
  {
    key: 'about_group', title: '更新与关于', rows: [
      { key: 'update', icon: $r('sys.symbol.arrow_clockwise'), label: '检查更新', desc: '检测手机端与服务端新版本', url: 'pages/UpdatePage', selfOnly: false },
      { key: 'changelog', icon: $r('sys.symbol.doc_text'), label: '更新日志', desc: '查看最近版本功能变化', url: 'pages/ChangelogPage', selfOnly: false },
      { key: 'about', icon: $r('sys.symbol.info_circle'), label: '关于 AVera', desc: '版本信息、设备环境与开源许可', url: 'pages/AboutPage', selfOnly: false },
      { key: 'logexport', icon: $r('sys.symbol.doc_text'), label: '导出排障日志', desc: '导出本地运行日志用于排查问题', url: '', selfOnly: false, action: '导出' }
    ]
  }
];

@Entry
@Component
struct SettingsPage {
  @State q: string = '';
  /** 从子页返回时刷新实时状态摘要（主题名、列数、连接地址、抽卡张数）。 */
  @State themeName: string = Theme.paletteOf(Theme.paletteKey).name;
  @State themeAccent: string = Theme.ACCENT;
  @State themeInk: string = Theme.ACCENT_INK;
  @State themeCard: string = Theme.CARD;
  @State hostLabel: string = '';
  @State onWan: boolean = false;
  @State modeLabel: string = '自动';
  @State posterCols: number = 3;
  @State gachaCount: number = 10;
  @State shortsBgLabel: string = '海报底';
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaIsAdmin') isAdmin: boolean = true;
  @StorageProp('averaCanUseAi') canUseAi: boolean = true;
  @StorageProp('averaDisplayName') displayName: string = '';
  @StorageProp('averaUserName') userName: string = '';
  @StorageProp('amaneAiKnown') aiKnown: boolean = false;
  @StorageProp('amaneAiConfigured') aiConfigured: boolean = false;
  @StorageProp('amaneAiPaused') aiPaused: boolean = false;
  @StorageProp('amaneAiModel') aiModel: string = '';
  @StorageProp('update_dot_client') dotClient: boolean = false;
  @StorageProp('update_dot_server') dotServer: boolean = false;
  @StorageProp('update_ver_client') verClient: string = '';
  @StorageProp('update_ver_server') verServer: string = '';
  private navStack: NavPathStack = new NavPathStack();

  private syncSummary(): void {
    const pal = Theme.paletteOf(Theme.paletteKey);
    this.themeName = pal.name;
    this.themeAccent = pal.accent;
    this.themeInk = pal.ink;
    this.themeCard = pal.card;
    this.hostLabel = Store.I.amane.replace('http://', '').replace('https://', '');
    this.onWan = Store.I.onWan;
    this.modeLabel = Store.I.mode === MODE_LAN ? '局域网' : (Store.I.mode === MODE_WAN ? '外网' : '自动');
    this.posterCols = Personalize.cols();
    this.gachaCount = Store.I.gachaCount;
    this.shortsBgLabel = Store.I.prefString('shorts_poster_bg', '1') !== '0' ? '海报底' : '纯黑边';
  }

  aboutToAppear(): void {
    this.syncSummary();
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
    this.syncSummary();
    if (this.canUseAi) {
      refreshAiStatus().catch(() => {});
    }
  }

  private visible(row: NavRow): boolean {
    if (row.adminOnly === true) {
      return this.isAdmin && Store.I.ready;
    }
    if (row.aiOnly === true) {
      return this.canUseAi;
    }
    if (row.selfOnly && !AppConfig.ENABLE_INGEST) {
      return false;
    }
    if (row.needOk === true && !AppConfig.ENABLE_OK) {
      return false;
    }
    if (row.needCast === true && Store.I.prefString('enable_cast', '0') !== '1') {
      return false;
    }
    if (row.needTools === true && !AppConfig.ENABLE_INGEST && !AppConfig.ENABLE_OK) {
      return false;
    }
    return true;
  }

  private rowsOf(g: NavGroup): NavRow[] {
    return g.rows.filter((r: NavRow) => this.visible(r));
  }

  /** 每行右侧真实摘要（纯本地即时状态，不编造假数据）。 */
  private summaryOf(key: string): string {
    if (key === 'conn') {
      return `${this.modeLabel} · ${this.onWan ? '外网' : '局域网'}`;
    }
    if (key === 'account') {
      return this.displayName.length > 0 ? this.displayName : this.userName;
    }
    if (key === 'appearance') {
      return `${this.themeName} · ${this.posterCols}列`;
    }
    if (key === 'home') {
      return `抽卡 ${this.gachaCount} 张`;
    }
    if (key === 'player') {
      return 'mpv';
    }
    if (key === 'shorts') {
      return this.shortsBgLabel;
    }
    if (key === 'ai_api') {
      if (!this.aiKnown) {
        return '';
      }
      if (this.aiConfigured) {
        return this.aiPaused ? '已暂停' : (this.aiModel.length > 0 ? this.aiModel : '已配置');
      }
      return '未配置';
    }
    if (key === 'update') {
      if (this.dotClient) {
        return this.verClient.length > 0 ? `新版 v${this.verClient}` : '有新版本';
      }
      if (this.dotServer) {
        return this.verServer.length > 0 ? `服务端 ${this.verServer}` : '服务端有更新';
      }
      return '已是最新';
    }
    if (key === 'about') {
      const dash: number = AppConfig.APP_VERSION.indexOf('-');
      const clean: string = dash > 0 ? AppConfig.APP_VERSION.substring(0, dash) : AppConfig.APP_VERSION;
      return `v${clean}`;
    }
    return '';
  }

  private norm(s: string): string {
    return s.replace(/\s+/g, '').toLowerCase();
  }

  private scoreOf(r: NavRow, q: string): number {
    const query: string = this.norm(q);
    if (query.length === 0) {
      return 0;
    }
    const label: string = this.norm(r.label);
    if (label === query) {
      return 100;
    }
    if (label.startsWith(query)) {
      return 90;
    }
    if (label.includes(query)) {
      return 80;
    }
    const kw: string = this.norm(NAV_KEYWORDS[r.key] === undefined ? '' : NAV_KEYWORDS[r.key]);
    if (kw.length > 0 && kw.includes(query)) {
      return 60;
    }
    if (this.norm(r.desc).includes(query)) {
      return 40;
    }
    if (query.length >= 2 && kw.length > 0) {
      let hit: number = 0;
      for (let i = 0; i < query.length; i++) {
        if (kw.includes(query.charAt(i))) {
          hit++;
        }
      }
      if (hit === query.length) {
        return 20;
      }
    }
    return 0;
  }

  private hits(): NavRow[] {
    const out: NavRow[] = [];
    const scores: number[] = [];
    for (let gi = 0; gi < GROUPS.length; gi++) {
      const rows: NavRow[] = this.rowsOf(GROUPS[gi]);
      for (let ri = 0; ri < rows.length; ri++) {
        const s: number = this.scoreOf(rows[ri], this.q);
        if (s <= 0) {
          continue;
        }
        let pos: number = out.length;
        for (let i = 0; i < scores.length; i++) {
          if (s > scores[i]) {
            pos = i;
            break;
          }
        }
        out.splice(pos, 0, rows[ri]);
        scores.splice(pos, 0, s);
      }
    }
    return out;
  }

  private groupTitleOf(key: string): string {
    for (let gi = 0; gi < GROUPS.length; gi++) {
      const rows: NavRow[] = GROUPS[gi].rows;
      for (let ri = 0; ri < rows.length; ri++) {
        if (rows[ri].key === key) {
          return GROUPS[gi].title;
        }
      }
    }
    return '';
  }

  private open(row: NavRow): void {
    if (row.key === 'logexport') {
      this.exportLog();
      return;
    }
    if (row.key === 'visual_channels') {
      router.pushUrl({ url: row.url, params: { manage: true } });
      return;
    }
    router.pushUrl({ url: row.url });
  }

  private async exportLog(): Promise<void> {
    const ctx = getContext(this) as common.UIAbilityContext;
    promptAction.showToast({ message: `正在导出（${AppLog.count()} 行）…` });
    const msg: string = await AppLog.export(ctx);
    promptAction.showToast({ message: msg, duration: 6000 });
    AppLog.mark('settings', `导出日志：${msg}`);
  }

  /** 顶部快捷状态条：左进服务器连接，右进外观与布局。 */
  @Builder
  StatusStrip() {
    Row({ space: 10 }) {
      Row({ space: 10 }) {
        Row()
          .width(8)
          .height(8)
          .borderRadius(4)
          .backgroundColor(this.onWan ? '#F4C97E' : '#45B075')
        Column({ space: 2 }) {
          Text(this.onWan ? '外网已连接' : '局域网已连接')
            .fontSize(13.5)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
          Text(this.hostLabel)
            .fontSize(10.5)
            .fontColor(Theme.TEXT_FAINT)
            .fontFeature('"tnum" 1')
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)
      }
      .layoutWeight(1)
      .alignItems(VerticalAlign.Center)
      .onClick(() => {
        router.pushUrl({ url: 'pages/SettingsConnectionPage' });
      })

      Divider()
        .vertical(true)
        .height(24)
        .strokeWidth(0.5)
        .color('#1CFFFFFF')

      Row({ space: 7 }) {
        Row()
          .width(8)
          .height(8)
          .borderRadius(4)
          .backgroundColor(this.themeAccent)
        Text(this.themeName)
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor(this.themeInk)
          .padding({ left: 9, right: 9, top: 4, bottom: 4 })
          .backgroundColor(Theme.alphaOf(this.themeAccent, 0.18))
          .border({ width: 0.5, color: Theme.alphaOf(this.themeInk, 0.44) })
          .borderRadius(Theme.R_PILL)
        SettingsChevron({ glyphSize: 12 })
      }
      .alignItems(VerticalAlign.Center)
      .onClick(() => {
        router.pushUrl({ url: 'pages/SettingsAppearancePage' });
      })
    }
    .width('100%')
    .padding({ left: 14, right: 12, top: 12, bottom: 12 })
    .backgroundColor(this.themeCard)
    .linearGradient({
      angle: 140,
      colors: [[Theme.alphaOf(this.themeAccent, 0.10), 0.0], ['#00000000', 0.60]]
    })
    .borderRadius(16)
    .border({ width: 0.75, color: Theme.STROKE })
  }

  @Builder
  NavRowView(r: NavRow, sub: string) {
    Row({ space: 12 }) {
      SettingsIconTile({
        icon: r.icon,
        tileSize: 36,
        iconSize: 17,
        accent: this.themeAccent,
        ink: this.themeInk,
        danger: r.danger === true
      })
      Column({ space: 2 }) {
        Text(r.label)
          .fontSize(14.5)
          .fontWeight(FontWeight.Medium)
          .fontColor(r.danger === true ? Theme.DANGER : Theme.TEXT)
        Text(sub)
          .fontSize(11)
          .fontColor(Theme.TEXT_FAINT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      .alignItems(HorizontalAlign.Start)
      .layoutWeight(1)

      if (r.action !== undefined) {
        Text(r.action)
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor(r.danger === true ? Theme.DANGER : this.themeInk)
          .padding({ left: 11, right: 11, top: 5, bottom: 5 })
          .backgroundColor(r.danger === true ? Theme.alphaOf(Theme.DANGER, 0.16) : Theme.alphaOf(this.themeAccent, 0.18))
          .border({
            width: 0.5,
            color: r.danger === true ? Theme.alphaOf(Theme.DANGER, 0.42) : Theme.alphaOf(this.themeInk, 0.44)
          })
          .borderRadius(Theme.R_PILL)
      } else {
        if (r.key === 'update' && (this.dotClient || this.dotServer)) {
          Text(this.summaryOf(r.key))
            .fontSize(10.5)
            .fontWeight(FontWeight.Medium)
            .fontColor(this.themeInk)
            .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 })
            .backgroundColor(Theme.alphaOf(this.themeAccent, 0.18))
            .border({ width: 0.5, color: Theme.alphaOf(this.themeInk, 0.42) })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 2 })
        } else if (this.summaryOf(r.key).length > 0) {
          Text(this.summaryOf(r.key))
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .fontFeature('"tnum" 1')
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .constraintSize({ maxWidth: 110 })
            .margin({ right: 2 })
        }
        SettingsChevron({ glyphSize: 13 })
      }
    }
    .width('100%')
    .padding({ left: 14, right: 14, top: 11, bottom: 11 })
    .onClick(() => {
      this.open(r);
    })
  }

  @Builder
  TitleBar() {
    Column() {
      Row({ space: 10 }) {
        GlassBack({
          mat: true,
          onTap: () => {
            router.back();
          }
        })
        PageTitle({ text: '设置', fs: 18 })
        GlassSearchBar({
          placeholder: '搜索设置',
          boxH: 40,
          rowH: 46,
          radius: 20,
          iconSize: 17,
          onCommit: (kw: string) => {
            this.q = kw;
          }
        })
          .layoutWeight(1)
      }
      .height(46)
      .alignItems(VerticalAlign.Center)
      .width('100%')
      .padding({ left: 8, right: Theme.PAGE_PAD })
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.topInset })
  }

  private barH(): number {
    return this.topInset + 46;
  }

  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleBar();
      },
      height: 46 + this.topInset
    };
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow({ accent: this.themeAccent })

        Scroll() {
          Column({ space: 16 }) {
            Blank().height(this.barH() + 6)

            if (this.q.trim().length > 0) {
              Column() {
                ForEach(this.hits(), (r: NavRow, idx: number) => {
                  Column() {
                    if (idx > 0) {
                      SettingsRowDivider()
                    }
                    this.NavRowView(r, `${this.groupTitleOf(r.key)} · ${r.desc}`)
                  }
                  .width('100%')
                }, (r: NavRow) => `hit-${r.key}-${this.themeName}`)

                if (this.hits().length === 0) {
                  Text('没有找到相关设置，换个词试试（例如「字幕」「主题」）')
                    .fontSize(12)
                    .fontColor(Theme.TEXT_FAINT)
                    .padding({ left: 16, right: 16, top: 18, bottom: 18 })
                    .width('100%')
                }
              }
              .width('100%')
              .backgroundColor(this.themeCard)
              .borderRadius(18)
              .border({ width: 0.75, color: Theme.STROKE })
              .clip(true)
            } else {
              this.StatusStrip()

              ForEach(GROUPS, (g: NavGroup) => {
                if (this.rowsOf(g).length > 0) {
                  Column({ space: 8 }) {
                    SettingsSectionTitle({ title: g.title })

                    Column() {
                      ForEach(this.rowsOf(g), (r: NavRow, idx: number) => {
                        Column() {
                          if (idx > 0) {
                            SettingsRowDivider()
                          }
                          this.NavRowView(r, r.desc)
                        }
                        .width('100%')
                      }, (r: NavRow) => `row-${r.key}-${this.themeName}-${this.posterCols}-${this.gachaCount}-${this.onWan ? 1 : 0}`)
                    }
                    .width('100%')
                    .backgroundColor(this.themeCard)
                    .borderRadius(18)
                    .border({ width: 0.75, color: Theme.STROKE })
                    .clip(true)
                  }
                  .width('100%')
                }
              }, (g: NavGroup) => `g-${g.key}-${this.themeName}`)
            }
          }
          .width('100%')
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() })
        }
        .width('100%')
        .height('100%')
        .scrollBar(BarState.Off)
        .edgeEffect(EdgeEffect.Spring)
      }
      .width('100%')
      .height('100%')
      .backgroundColor(Theme.BG)
    }
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
    .mode(NavigationMode.Stack)
    .hideBackButton(true)
    .hideToolBar(true)
    .title(this.titleConfig(), { barStyle: BarStyle.STACK })
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }
}
