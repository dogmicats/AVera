import { httpGet, httpPost, HttpError } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';

interface SeriesLaunch { browse?: boolean; following?: boolean; }
interface SeriesWrite { source?: string; key?: string; enabled?: boolean; refresh?: boolean; revision?: number; }
interface SeriesBoard { reference?: boolean; source: string; name: string; count: number; checked_at: string; checking: boolean; warning: string; issue?: string; retry?: string; notice?: string; }
interface SeriesEpisode { number: number; page_url: string; }
interface SeriesItem {
  key: string;
  title: string;
  source: string;
  source_name: string;
  site_origin?: string;
  status: string;
  rank: number;
  disabled?: boolean;
  notice?: string;
  same_title?: string[];
  reference: boolean;
  page_url: string;
  episodes: SeriesEpisode[];
  following: boolean;
  checking: boolean;
  checked_at: string;
  warning: string;
  new_numbers: number[];
  revision: number;
}
interface SeriesDirectory {
  active: boolean | null;
  more: boolean;
  pending: number;
  can_fetch: boolean;
  supports_repair?: boolean;
  supports_site_rules?: boolean;
  checking: boolean;
  unread: number;
  boards: SeriesBoard[];
  items: SeriesItem[];
  message: string;
}

function publicPage(source: string, url: string, approved?: string): boolean {
  if (!url || url.length > 1024) { return false; }
  if (approved !== undefined) {
    if (!approved || approved.length > 261 ||
      !/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$/.test(approved) ||
      /\.(?:local|lan|home|internal|localhost|onion|arpa)$/.test(approved) || !url.startsWith(approved + '/')) {
      return false;
    }
    const path: string = url.slice(approved.length);
    return /^\/[a-zA-Z0-9._~/-]{1,420}$/.test(path) && !path.includes('//') &&
      !path.split('/').some((part: string) => part === '.' || part === '..');
  }
  if (source === 'ai') {
    return /^https:\/\/www\.ysttv\.com\/duanju\/[1-9]\d*-[\w-]+\/(?:[1-9]\d*\/)?$/.test(url);
  }
  const origin: string = source === 'recent' ? 'https://hongguopian.com'
    : source === 'net' ? 'https://appnetflav.com' : source === 'happ' ? 'https://apphongguo.com' : '';
  return origin.length > 0 && url.startsWith(origin) &&
    /^\/vod\/(?:detail\/id\/[1-9]\d*|play\/id\/[1-9]\d*\/sid\/1\/nid\/[1-9]\d*)\.html$/.test(url.slice(origin.length));
}

function stamp(value: string): string {
  if (!value) { return ''; }
  const d: Date = new Date(value);
  if (Number.isNaN(d.getTime())) { return ''; }
  return `${d.getMonth()+1}/${d.getDate()} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`;
}

@Component
export struct DramaCatalog {
  @Link manual: boolean;
  @StorageProp('averaSiteRulesEpoch') @Watch('onSiteChange') siteEpoch: number = 0;
  @Prop admin: boolean = false;
  firstSession: boolean = false;
  openSource: (url: string) => void = () => {};
  @State tab: number = 0;
  @State filterText: string = '';
  @State expanded: string = '';
  @State directory: SeriesDirectory | undefined = undefined;
  @State busy: boolean = false;
  @State error: string = '';
  @State message: string = '';
  @State settings: boolean = false;
  @State explained: string = '';
  @State version: number = 0;
  private alive: boolean = true;
  private seq: number = 0;
  private poll: number = -1;
  private session: AccountSession = Store.I.captureSession();
  private scroll: Scroller = new Scroller();

  aboutToAppear(): void {
    this.alive = true;
    const params: SeriesLaunch = this.getUIContext().getRouter().getParams() as SeriesLaunch;
    this.tab = params?.following === true ? 1 : 0;
    this.load(this.firstSession && this.admin && params?.browse === true ? '/visit' : '');
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.seq++;
    this.stopTimer();
  }

  private stopTimer(): void {
    if (this.poll !== -1) {
      clearTimeout(this.poll);
      this.poll = -1;
    }
  }

  private current(): boolean {
    return this.alive && Store.I.ready && Store.I.isSessionCurrent(this.session);
  }

  private async load(route: string = '', body: SeriesWrite = {}): Promise<void> {
    if (!this.current() || this.busy) { return; }
    this.stopTimer();
    const ticket: number = ++this.seq;
    this.error = '';
    this.busy = route.length > 0;
    if (this.busy) { this.message = ''; }
    const url: string = `${Store.I.user}/api/v1/short-dramas/catalog${route}`;
    try {
      const raw: string = this.busy ? await httpPost(url, Store.I.token, JSON.stringify(body), 25000)
        : await httpGet(url, Store.I.token);
      if (!this.current() || ticket !== this.seq) { return; }
      const data: SeriesDirectory = JSON.parse(raw) as SeriesDirectory;
      if (!Array.isArray(data.items) || !Array.isArray(data.boards)) { throw new Error('directory'); }
      data.items = data.items.filter((item: SeriesItem) =>
        item && typeof item.title === 'string' && typeof item.source_name === 'string' &&
        Array.isArray(item.episodes) && Array.isArray(item.new_numbers));
      this.directory = data;
      this.version++;
      if (route.length > 0) { this.message = data.message; }
      const waiting: boolean = data.active === true && data.pending > 0;
      if (!this.manual && (data.checking || waiting)) {
        this.poll = setTimeout(() => {
          if (this.current() && this.seq === ticket && !this.manual) { this.load(); }
        }, data.checking ? 1200 : 10000);
      }
    } catch (err) {
      if (!this.current() || ticket !== this.seq) { return; }
      if (err instanceof HttpError && (err.code === 401 || err.code === 403)) {
        this.directory = undefined;
        this.error = '当前账号无法查看或操作短剧，请重新登录或切换账号。';
      } else if (err instanceof HttpError && err.code === 409) {
        this.error = '目录或追更状态有变化，请重新读取后再试。';
      } else {
        this.error = '暂时读不到短剧目录，可以重试或查看「我的来源」。';
      }
    } finally {
      if (this.current() && this.seq === ticket) { this.busy = false; }
    }
  }

  private onSiteChange(): void {
    if (this.current() && this.directory && !this.manual) { this.load(); }
  }

  private editSite(source: string = ''): void {
    if (!this.canManage() || !this.current()) { return; }
    this.getUIContext().getRouter().pushUrl({ url: 'pages/SiteRules',
      params: { focus: source ? 'drama.' + source : '', group: '短剧' } });
  }

  private choose(next: number): void {
    if (this.tab === next) { return; }
    const wasManual: boolean = this.manual;
    if (next === 3) { this.stopTimer(); }
    if (!wasManual) { this.scroll.scrollEdge(Edge.Top); }
    this.tab = next;
    this.explained = '';
    this.manual = next === 3;
    this.expanded = '';
    this.message = '';
    this.filterText = '';
    this.settings = false;
    if (wasManual) { this.load(); }
  }

  private canManage(): boolean { return this.admin && this.directory?.can_fetch === true; }
  private active(): boolean { return this.directory?.active === true; }

  private visibleItems(): SeriesItem[] {
    if (!this.directory) { return []; }
    const q: string = this.filterText.trim().toLowerCase();
    return this.directory.items.filter((it: SeriesItem) =>
      (this.tab === 2 ? it.reference : this.tab === 1 ? it.following : !it.reference) &&
      (!q || `${it.title} ${it.source_name}`.toLowerCase().includes(q)));
  }

  private sourceSummary(): string {
    const boards = this.boards();
    const loaded = boards.filter((b: SeriesBoard) => b.count > 0);
    if (loaded.length === 0) { return ''; }
    const total = loaded.reduce((sum: number, b: SeriesBoard) => sum + b.count, 0);
    const summary = `${loaded.length} 个来源 · ${total} 条`;
    if (boards.some((b: SeriesBoard) => b.checking)) { return summary + ' · 正在查新…'; }
    if (this.directory?.supports_repair) { return summary; }
    const issues = boards.filter((b: SeriesBoard) => b.warning.length > 0).length;
    return !this.active() || issues === 0 ? summary :
      summary + ` · ${issues} 个来源暂未更新` + (this.canManage() ? '，可在站外设置查看' : '');
  }

  private boards(): SeriesBoard[] {
    if (!this.directory) { return []; }
    return this.directory.boards.filter((b: SeriesBoard) =>
      (b.reference ?? (b.source === 'charts' || b.source === 'calendar')) === (this.tab === 2));
  }

  private expand(item: SeriesItem): void {
    this.expanded = this.expanded === item.key ? '' : item.key;
    if (this.expanded && this.canManage() && this.active() && !item.checking && !item.disabled) {
      this.load('/episodes', { key: item.key });
    }
  }

  private alternatives(item: SeriesItem): SeriesItem[] {
    const keys = item.same_title;
    if (!keys || !keys.length || !this.directory) { return []; }
    return this.directory.items.filter((other: SeriesItem) => keys.includes(other.key) &&
      other.source !== item.source && !other.disabled && publicPage(other.source, other.page_url, other.site_origin));
  }

  @Builder
  SourceStatus(b: SeriesBoard) {
    Row({ space: 8 }) {
      if (b.issue && !b.checking) {
        Row({ space: 5 }) {
          Circle().width(6).height(6).fill(Theme.GOLD)
          Text(`${b.name} · ${b.issue} ${this.explained === b.source ? '⌃' : '⌄'}`)
            .fontColor(Theme.TEXT).fontSize(12).lineHeight(18).layoutWeight(1)
        }.layoutWeight(1).constraintSize({ minHeight: 38 })
          .onClick(() => { this.explained = this.explained === b.source ? '' : b.source; })
      } else {
        Text(b.name + ' · ' + (b.checking ? '正在核对…' : (b.warning || b.notice || '')))
          .fontColor(Theme.TEXT_DIM).fontSize(12).lineHeight(18).layoutWeight(1)
      }
      if (this.canManage() && this.active() && (b.retry === 'board' || b.retry === 'more')) {
        this.Action(b.retry === 'more' ? '重试这一页' : '重试此来源', false, !this.busy && !b.checking,
          () => { this.load('/retry', { source: b.source }); })
      }
    }.width('100%')
    if (this.explained === b.source && b.issue && !b.checking) {
      this.Info(b.warning)
      if (this.canManage() && this.directory?.supports_site_rules) {
        this.Action('修复站点', false, !this.busy, () => { this.editSite(b.source); })
      }
    }
  }

  private episodes(item: SeriesItem): SeriesEpisode[] {
    return item.episodes.filter((e: SeriesEpisode) => e.number > 0 && publicPage(item.source, e.page_url, item.site_origin));
  }

  @Builder
  Action(label: string, lit: boolean, enabled: boolean, run: () => void) {
    Text(label).fontSize(12).fontWeight(lit ? FontWeight.Medium : FontWeight.Normal)
      .fontColor(lit ? Theme.ACCENT_INK : Theme.TEXT).textAlign(TextAlign.Center)
      .constraintSize({ minHeight: 38, maxWidth: '100%' }).padding({ left: 12, right: 12, top: 7, bottom: 7 })
      .backgroundColor(lit ? Theme.ACCENT_SOFT : Theme.CARD).borderRadius(Theme.R_PILL)
      .border({ width: 0.75, color: lit ? Theme.STROKE_HI : Theme.STROKE })
      .margin({ right: 6, bottom: 6 }).opacity(enabled ? 1 : 0.52)
      .enabled(enabled).onClick(() => { if (enabled) { run(); } })
  }

  // Read state in the text node. An eager string passed through @Builder would
  // preserve the pre-request caption even after the catalog has arrived.
  @Builder
  Tab(index: number, caption: string) {
    Text(index === 1 && (this.directory?.unread ?? 0) > 0
      ? `我的追更 · ${this.directory?.unread} 部有新集` : caption)
      .fontSize(12).fontWeight(this.tab === index ? FontWeight.Medium : FontWeight.Normal)
      .fontColor(this.tab === index ? Theme.ACCENT_INK : Theme.TEXT).textAlign(TextAlign.Center)
      .constraintSize({ minHeight: 38, maxWidth: '100%' }).padding({ left: 11, right: 11, top: 7, bottom: 7 })
      .backgroundColor(this.tab === index ? Theme.ACCENT_SOFT : Theme.CARD).borderRadius(Theme.R_PILL)
      .border({ width: 0.75, color: this.tab === index ? Theme.STROKE_HI : Theme.STROKE })
      .margin({ right: 5, bottom: 6 }).onClick(() => { this.choose(index); })
  }

  @Builder
  Info(copy: string, color: string = Theme.TEXT_DIM) {
    Text(copy).fontSize(12).fontColor(color).lineHeight(18).width('100%')
  }

  @Builder
  RowCard(item: SeriesItem) {
    Column({ space: 6 }) {
      Text(`${item.rank > 0 ? '#' + String(item.rank) + '  ' : ''}${item.title}`)
        .fontWeight(FontWeight.Medium).fontSize(15).fontColor(Theme.TEXT).width('100%')
      this.Info(`${item.source_name} · ${item.status}`)
      if (item.warning) { this.Info(item.warning, Theme.GOLD) }
      else if (item.notice && !item.checking) { this.Info(item.notice, Theme.ACCENT_INK) }
      if (item.new_numbers.length > 0) {
        this.Info(`新到第 ${item.new_numbers.slice(0,8).join('、')} 集${item.new_numbers.length > 8 ? ' 等' : ''}`, Theme.ACCENT_INK)
      }
      if (!item.reference) {
        Flex({ wrap: FlexWrap.Wrap }) {
          this.Action(this.expanded === item.key ? '收起' : item.disabled ? '查看记录' : '查看分集', false, !this.busy, () => { this.expand(item); })
          this.Action(item.following ? '取消追更' : '追更', !item.following, !this.busy && ((this.active() && !item.disabled) || item.following),
            () => { this.load('/follow', { key: item.key, enabled: !item.following }); })
        }.width('100%')
        if (this.expanded === item.key) {
          Divider().color(Theme.STROKE)
          this.Info(item.checked_at ? `上次核对 ${stamp(item.checked_at)}` : '分集在原站打开')
          if (item.disabled) {
            this.Info(item.episodes.length ? `上次列出 ${item.episodes.length} 集，已停用旧链接。` : '没有可用的旧链接。')
          } else if (this.episodes(item).length > 0) {
            Flex({ wrap: FlexWrap.Wrap }) {
              ForEach(this.episodes(item), (ep: SeriesEpisode) => {
                this.Action(`第${ep.number}集${item.new_numbers.includes(ep.number) ? ' · 新' : ''}`, item.new_numbers.includes(ep.number),
                  true, () => { if (this.current()) { this.openSource(ep.page_url); } })
              }, (ep: SeriesEpisode) => String(ep.number))
            }.width('100%')
          } else {
            this.Info(item.checking ? '正在核对最新分集…' : !this.active() ? '已暂停站外核对' : !this.canManage() ?
              (item.following ? '服务器将定时核对这部剧。' : '可到原站选集，或追更后由服务器核对。') : '暂无可直达的公开分集')
          }
          Flex({ wrap: FlexWrap.Wrap }) {
            if (item.new_numbers.length > 0) {
              this.Action('标记这次已读', true, !item.checking && !this.busy,
                () => { this.load('/seen', { key: item.key, revision: item.revision }); })
            }
            if (this.active() && this.canManage() && !item.disabled) {
              this.Action(item.checking ? '核对中' : this.directory?.supports_repair ? '重新找链接' : '重新核对',
                false, !item.checking && !this.busy, () => {
                  if (this.directory?.supports_repair) { this.load('/repair', { key: item.key }); }
                  else { this.load('/episodes', { key: item.key, refresh: true }); }
                })
            }
            if (!item.disabled && publicPage(item.source, item.page_url, item.site_origin)) {
              this.Action('原站 ↗', false, true, () => { if (this.current()) { this.openSource(item.page_url); } })
            }
          }.width('100%')
          if (this.alternatives(item).length > 0) {
            this.Info('其他来源有同名剧，请核对版本')
            Flex({ wrap: FlexWrap.Wrap }) {
              ForEach(this.alternatives(item), (other: SeriesItem) => {
                this.Action(other.source_name + ' ↗', false, true, () => {
                  if (this.current()) { this.openSource(other.page_url); }
                })
              }, (other: SeriesItem) => other.key + '-' + String(this.version))
            }.width('100%')
          }
        }
      }
    }.alignItems(HorizontalAlign.Start).width('100%').padding(12).borderRadius(Theme.R_CARD)
    .backgroundColor(Theme.CARD).border({ width: 0.75, color: item.new_numbers.length > 0 ? Theme.ACCENT_INK : Theme.STROKE })
  }

  @Builder
  Header() {
    Column({ space: 6 }) {
      if (this.error) {
        this.Info(this.error, Theme.GOLD)
        this.Action('重新读取', false, !this.busy, () => { this.load(); })
      }
      if (!this.directory && !this.error) { this.Info('正在读取短剧目录…') }
      if (this.directory) {
        if (this.canManage()) {
          Flex({ wrap: FlexWrap.Wrap }) {
            if (this.active()) {
              this.Action('查新', false, !this.busy && !this.directory.checking, () => { this.load('/refresh'); })
            }
            this.Action('站外设置', false, true, () => { this.settings = !this.settings; })
          }.width('100%')
        }
        if (!this.active() || this.settings) {
          if (!this.active()) { this.Info(this.directory.active === null ? '还没有查询站外目录。' : '站外更新已暂停，保留上次结果。') }
          if (this.canManage()) {
            this.Info('服务器访问公开目录和选集页，仅追更后约每 4 小时核对。开关影响全服，个人追更各自可见。')
            if (this.settings && this.directory.supports_site_rules) {
              this.Action('站点规则', false, !this.busy, () => { this.editSite(); })
            }
            this.Action(this.active() ? '暂停全服站外更新' : this.directory.active === null ? '查看站外新剧' : '恢复全服站外更新',
              true, !this.busy, () => { this.settings = false; this.load('/setting', { enabled: !this.active() }); })
          } else {
            this.Info('请管理员开启站外更新。')
          }
        }
        this.Info(this.tab === 2 ? '黄果仅列推荐及更新进度，没有逐集入口。排名不代表实时播放量。'
          : this.tab === 1 ? '新集优先。补上的缺集也会提醒，标记已读不影响观看记录。'
          : '追更之后，新集会出现在个人动态。分集在原站打开。')
        if (this.tab === 0 && !this.settings && this.sourceSummary().length > 0) {
          this.Info(this.sourceSummary())
        } else if (this.tab === 2 || (this.tab === 0 && (this.settings || (this.active() && !this.directory.checking)))) {
          ForEach(this.boards(), (b: SeriesBoard) => {
            this.Info(`${b.name} · ${b.count} 条  ${b.checking ? '查询中…' : stamp(b.checked_at)}`)
            if (!this.directory?.supports_repair && b.warning) { this.Info(b.warning, Theme.GOLD) }
          }, (b: SeriesBoard) => `${b.source}-${this.version}`)
        }
        if (this.directory.supports_repair && (this.tab !== 1 || this.settings)) {
          ForEach(this.boards(), (b: SeriesBoard) => {
            if (b.warning || b.notice) {
              this.SourceStatus(b)
            }
          }, (b: SeriesBoard) => `issue-${b.source}-${this.version}`)
        }
        if (this.tab === 1 && this.directory.pending > 0) { this.Info(`还有 ${this.directory.pending} 部排队等候核对，可稍后回来查看。`) }
        if (this.message) { this.Info(this.message, Theme.ACCENT_INK) }
        if (this.visibleItems().length > 0 || this.filterText.length > 0) {
          TextInput({ text: this.filterText, placeholder: '找剧名、来源' }).width('100%').height(40)
            .fontColor(Theme.TEXT).placeholderColor(Theme.TEXT_DIM).backgroundColor(Theme.CARD)
            .borderRadius(Theme.R_PILL).maxLength(96).onChange((s: string) => { this.filterText = s; })
        }
        if (this.visibleItems().length === 0) {
          if (this.filterText) { this.Info('当前列表没有匹配的短剧') }
          else if (this.tab === 1) { this.Action('还没追剧，去挑一部', false, true, () => { this.choose(0); }) }
          else if (this.active()) { this.Info(this.directory.checking ? '正在查询公开目录…' : '暂无可显示的剧目，稍后可再查。') }
        }
      }
    }.alignItems(HorizontalAlign.Start).width('100%')
  }

  build() {
    Column() {
      Flex({ wrap: FlexWrap.Wrap }) {
        this.Tab(0, '站外新剧')
        this.Tab(1, '我的追更')
        this.Tab(2, '黄果榜单')
        this.Tab(3, '我的来源')
      }.width('100%')
      if (!this.manual) {
        List({ space: 10, scroller: this.scroll }) {
          ListItem() { this.Header() }
          ForEach(this.visibleItems(), (it: SeriesItem) => {
            ListItem() { this.RowCard(it) }
          }, (it: SeriesItem) => `${it.key}-${this.version}`)
          if (this.tab === 0 && this.canManage() && this.active() && this.directory?.more) {
            ListItem() {
              Row() {
                this.Action(this.directory?.checking ? '正在查询…' : '再找一页较早的剧', false,
                  !this.busy && !this.directory?.checking, () => { this.load('/more'); })
              }.width('100%').justifyContent(FlexAlign.Center)
            }
          }
        }.width('100%').layoutWeight(1).scrollBar(BarState.Off)
          .padding({ bottom: Theme.pageBottomSafe() })
      }
    }.width('100%').layoutWeight(this.manual ? 0 : 1).padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
  }
}
