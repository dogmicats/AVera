import { httpGet, httpPost, HttpError } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import {
  DramaEpisodePanel,
  DramaLibraryBadges,
  DramaLibraryInfo,
  DramaLibraryVersion,
  DramaPoster,
  computeLibraryStats,
  libraryFingerprint,
  openDramaVersion,
  parseDramaLibrary,
  safeDramaPosterUrl,
  safeDramaText,
  safeInt
} from './DramaLibrary';

interface SeriesLaunch { browse?: boolean; following?: boolean; }
interface SeriesWrite { source?: string; key?: string; enabled?: boolean; refresh?: boolean; revision?: number; }
interface SiteRulesParams { focus: string; group: string; }
interface SeriesBoard {
  reference?: boolean;
  source: string;
  name: string;
  count: number;
  checked_at: string;
  checking: boolean;
  warning: string;
  issue?: string;
  retry?: string;
  notice?: string;
}
interface SeriesEpisode { number: number; }
interface SeriesItem {
  key: string;
  title: string;
  source: string;
  source_name: string;
  status: string;
  reported: number;
  complete: boolean;
  rank: number;
  disabled: boolean;
  notice: string;
  same_title: string[];
  reference: boolean;
  episodes: SeriesEpisode[];
  following: boolean;
  checking: boolean;
  checked_at: string;
  warning: string;
  new_numbers: number[];
  revision: number;
  poster_url: string;
  library?: DramaLibraryInfo;
}
interface SeriesDirectory {
  active: boolean | null;
  more: boolean;
  pending: number;
  can_fetch: boolean;
  supports_repair?: boolean;
  supports_site_rules?: boolean;
  checking: boolean;
  covers_pending: boolean;
  unread: number;
  boards: SeriesBoard[];
  items: SeriesItem[];
  message: string;
}

function parseNumberList(raw: Object | undefined | null): number[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const src: Object[] = raw as Object[];
  const out: number[] = [];
  for (let i: number = 0; i < src.length; i++) {
    const n: number = safeInt(src[i]);
    if (n > 0 && out.indexOf(n) < 0) {
      out.push(n);
    }
  }
  out.sort((a: number, b: number) => a - b);
  return out;
}

function parseKeyList(raw: Object | undefined | null): string[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const src: Object[] = raw as Object[];
  const out: string[] = [];
  for (let i: number = 0; i < src.length; i++) {
    if (typeof src[i] !== 'string') {
      continue;
    }
    const v: string = (src[i] as string).trim();
    if (v.length > 0 && out.indexOf(v) < 0) {
      out.push(v);
    }
  }
  return out;
}

function parseEpisodes(raw: Object | undefined | null): SeriesEpisode[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const src: Object[] = raw as Object[];
  const seen: number[] = [];
  for (let i: number = 0; i < src.length; i++) {
    const entry: Object = src[i];
    if (entry === undefined || entry === null || typeof entry !== 'object' || Array.isArray(entry)) {
      continue;
    }
    const epObj: Record<string, Object> = entry as Record<string, Object>;
    const num: number = safeInt(epObj['number']);
    if (num > 0 && seen.indexOf(num) < 0) {
      seen.push(num);
    }
  }
  seen.sort((a: number, b: number) => a - b);
  const out: SeriesEpisode[] = [];
  for (let i: number = 0; i < seen.length; i++) {
    out.push({ number: seen[i] });
  }
  return out;
}

function parseDirectory(raw: string): SeriesDirectory {
  const parsed: Object = JSON.parse(raw) as Object;
  if (parsed === undefined || parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('directory');
  }
  const obj: Record<string, Object> = parsed as Record<string, Object>;
  const rawItems: Object | undefined = obj['items'];
  const rawBoards: Object | undefined = obj['boards'];
  if (!Array.isArray(rawItems) || !Array.isArray(rawBoards)) {
    throw new Error('directory');
  }

  const boards: SeriesBoard[] = [];
  const boardSrc: Object[] = rawBoards as Object[];
  for (let i: number = 0; i < boardSrc.length; i++) {
    const bRaw: Object = boardSrc[i];
    if (bRaw === undefined || bRaw === null || typeof bRaw !== 'object' || Array.isArray(bRaw)) {
      continue;
    }
    const b: Record<string, Object> = bRaw as Record<string, Object>;
    const source: string = typeof b['source'] === 'string' ? (b['source'] as string).trim() : '';
    const name: string = safeDramaText(b['name'], 64);
    const board: SeriesBoard = {
      source: source,
      name: name.length > 0 ? name : (source.length > 0 ? source : '未知来源'),
      count: Math.max(0, safeInt(b['count'])),
      checked_at: typeof b['checked_at'] === 'string' ? (b['checked_at'] as string).trim() : '',
      checking: b['checking'] === true,
      warning: safeDramaText(b['warning'], 220)
    };
    if (typeof b['reference'] === 'boolean') {
      board.reference = b['reference'] as boolean;
    }
    const issue: string = safeDramaText(b['issue'], 80);
    if (issue.length > 0) {
      board.issue = issue;
    }
    const retry: string = typeof b['retry'] === 'string' ? (b['retry'] as string).trim() : '';
    if (retry.length > 0) {
      board.retry = retry;
    }
    const notice: string = safeDramaText(b['notice'], 160);
    if (notice.length > 0) {
      board.notice = notice;
    }
    boards.push(board);
  }

  const items: SeriesItem[] = [];
  const itemSrc: Object[] = rawItems as Object[];
  for (let i: number = 0; i < itemSrc.length; i++) {
    const itRaw: Object = itemSrc[i];
    if (itRaw === undefined || itRaw === null || typeof itRaw !== 'object' || Array.isArray(itRaw)) {
      continue;
    }
    const it: Record<string, Object> = itRaw as Record<string, Object>;
    if (typeof it['title'] !== 'string' || typeof it['source_name'] !== 'string' ||
      !Array.isArray(it['episodes']) || !Array.isArray(it['new_numbers'])) {
      continue;
    }
    const rawKey: Object | undefined = it['key'];
    const key: string = typeof rawKey === 'string' && (rawKey as string).trim().length > 0
      ? (rawKey as string).trim()
      : `series-${i}`;
    const title: string = safeDramaText(it['title'], 160);
    const sourceName: string = safeDramaText(it['source_name'], 64);
    const item: SeriesItem = {
      key: key,
      title: title.length > 0 ? title : '未命名剧目',
      source: typeof it['source'] === 'string' ? (it['source'] as string).trim() : '',
      source_name: sourceName.length > 0 ? sourceName : '未知来源',
      status: safeDramaText(it['status'], 100),
      reported: Math.max(0, safeInt(it['reported'])),
      complete: it['complete'] === true,
      rank: Math.max(0, safeInt(it['rank'])),
      disabled: it['disabled'] === true,
      notice: safeDramaText(it['notice'], 180),
      same_title: parseKeyList(it['same_title']),
      reference: it['reference'] === true,
      episodes: parseEpisodes(it['episodes']),
      following: it['following'] === true,
      checking: it['checking'] === true,
      checked_at: typeof it['checked_at'] === 'string' ? (it['checked_at'] as string).trim() : '',
      warning: safeDramaText(it['warning'], 220),
      new_numbers: parseNumberList(it['new_numbers']),
      revision: Math.max(0, safeInt(it['revision'])),
      poster_url: safeDramaPosterUrl(it['poster_url']),
      library: parseDramaLibrary(it['library'])
    };
    items.push(item);
  }

  const activeRaw: Object | undefined = obj['active'];
  const activeVal: boolean | null = activeRaw === true ? true : (activeRaw === false ? false : null);
  return {
    active: activeVal,
    more: obj['more'] === true,
    pending: Math.max(0, safeInt(obj['pending'])),
    can_fetch: obj['can_fetch'] === true,
    supports_repair: obj['supports_repair'] === true,
    supports_site_rules: obj['supports_site_rules'] === true,
    checking: obj['checking'] === true,
    covers_pending: obj['covers_pending'] === true,
    unread: Math.max(0, safeInt(obj['unread'])),
    boards: boards,
    items: items,
    message: safeDramaText(obj['message'], 200)
  };
}

function stamp(value: string): string {
  if (!value) { return ''; }
  const d: Date = new Date(value);
  if (Number.isNaN(d.getTime())) { return ''; }
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

@Component
export struct DramaCatalog {
  @Link manual: boolean;
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('averaSiteRulesEpoch') @Watch('onSiteChange') siteEpoch: number = 0;
  @StorageProp('averaUserName') @Watch('onAccountChange') userName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountChange') userRole: string = '';
  @StorageProp('averaIsAdmin') @Watch('onAccountChange') storageAdmin: boolean = false;
  @Prop @Watch('onSessionChange') sessionEpoch: number = 0;
  @Prop admin: boolean = false;
  firstSession: boolean = false;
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
    this.session = Store.I.captureSession();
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
    return this.alive && Store.I.ready && Store.I.user.length > 0 && Store.I.token.trim().length > 0 &&
      Store.I.isSessionCurrent(this.session);
  }

  private onAccountChange(): void {
    if (!this.alive) {
      return;
    }
    if (!Store.I.isSessionCurrent(this.session) || !this.current()) {
      this.resetForSession();
    }
  }

  private onSessionChange(): void {
    if (!this.alive) {
      return;
    }
    this.resetForSession();
  }

  private resetForSession(): void {
    this.seq++;
    this.stopTimer();
    this.session = Store.I.captureSession();
    this.directory = undefined;
    this.expanded = '';
    this.busy = false;
    this.error = '';
    this.message = '';
    this.settings = false;
    this.explained = '';
    this.filterText = '';
    this.version++;
    if (this.current() && !this.manual) {
      this.load();
    }
  }

  private async load(route: string = '', body: SeriesWrite = {}): Promise<void> {
    if (!this.current() || this.busy) { return; }
    this.stopTimer();
    const ticket: number = ++this.seq;
    const reqSession: AccountSession = this.session;
    this.error = '';
    this.busy = route.length > 0;
    if (this.busy) { this.message = ''; }
    const url: string = `${Store.I.user}/api/v1/short-dramas/catalog${route}`;
    try {
      const raw: string = this.busy ? await httpPost(url, Store.I.token, JSON.stringify(body), 25000)
        : await httpGet(url, Store.I.token);
      if (!this.current() || !Store.I.isSessionCurrent(reqSession) || ticket !== this.seq) { return; }
      const data: SeriesDirectory = parseDirectory(raw);
      this.directory = data;
      if (this.expanded.length > 0 && !data.items.some((it: SeriesItem) => it.key === this.expanded)) {
        this.expanded = '';
      }
      this.version++;
      if (route.length > 0) { this.message = data.message; }
      const waiting: boolean = data.active === true && data.pending > 0;
      if (!this.manual && (data.checking || data.covers_pending || waiting)) {
        this.poll = setTimeout(() => {
          if (this.current() && Store.I.isSessionCurrent(reqSession) && this.seq === ticket && !this.manual) {
            this.load();
          }
        }, data.checking ? 1200 : (data.covers_pending ? 3000 : 10000));
      }
    } catch (err) {
      if (!this.current() || !Store.I.isSessionCurrent(reqSession) || ticket !== this.seq) { return; }
      if (err instanceof HttpError && (err.code === 401 || err.code === 403)) {
        this.directory = undefined;
        this.expanded = '';
        this.error = '当前账号无法查看或操作短剧，请重新登录或切换账号。';
      } else if (err instanceof HttpError && err.code === 409) {
        this.error = '目录或追更状态有变化，请重新读取后再试。';
      } else {
        this.error = '暂时读不到短剧目录，可以重试或查看「我的来源」。';
      }
    } finally {
      if (this.current() && Store.I.isSessionCurrent(reqSession) && this.seq === ticket) { this.busy = false; }
    }
  }

  private onSiteChange(): void {
    if (this.current() && this.directory && !this.manual) { this.load(); }
  }

  private editSite(source: string = ''): void {
    if (!this.canManage() || !this.current()) { return; }
    const params: SiteRulesParams = { focus: source ? 'drama.' + source : '', group: '短剧' };
    this.getUIContext().getRouter().pushUrl({ url: 'pages/SiteRules', params: params });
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
    if (this.expanded.length > 0 && !item.reference && this.canManage() && this.active() && !item.checking && !item.disabled && !this.busy) {
      this.load('/episodes', { key: item.key });
    }
  }

  private openLocalVersion(ver: DramaLibraryVersion): void {
    if (!this.current()) { return; }
    openDramaVersion(ver);
  }

  private alternativeSources(item: SeriesItem): string[] {
    const keys: string[] = item.same_title;
    if (keys.length === 0 || !this.directory) { return []; }
    const names: string[] = [];
    for (let i: number = 0; i < this.directory.items.length; i++) {
      const other: SeriesItem = this.directory.items[i];
      if (keys.indexOf(other.key) >= 0 && other.source !== item.source) {
        if (other.source_name.length > 0 && names.indexOf(other.source_name) < 0) {
          names.push(other.source_name);
        }
      }
    }
    return names;
  }

  private episodeNumbers(item: SeriesItem): number[] {
    const nums: number[] = [];
    for (let i: number = 0; i < item.episodes.length; i++) {
      if (item.episodes[i].number > 0) {
        nums.push(item.episodes[i].number);
      }
    }
    return nums;
  }

  private sourceProgress(item: SeriesItem): string {
    const parts: string[] = [item.source_name];
    if (item.status.length > 0) {
      parts.push(item.status);
      if (item.reported > 0 && !/\d/.test(item.status)) {
        parts.push(item.complete ? `共 ${item.reported} 集` : `更新至 ${item.reported} 集`);
      }
      if (item.complete && item.status.indexOf('完结') < 0 && item.status.indexOf('全') < 0) {
        parts.push('已完结');
      }
    } else if (item.reported > 0) {
      parts.push(item.complete ? `共 ${item.reported} 集 · 已完结` : `更新至 ${item.reported} 集`);
    } else if (item.complete) {
      parts.push('已完结');
    }
    if (item.disabled) {
      parts.push('来源已停用');
    }
    return parts.join(' · ');
  }

  private newReminderText(item: SeriesItem): string {
    if (item.new_numbers.length === 0) { return ''; }
    const shown: string = item.new_numbers.slice(0, 6).join('、');
    return `新集提醒 · 第 ${shown} 集${item.new_numbers.length > 6 ? ' 等' : ''}`;
  }

  private episodeEmptyHint(item: SeriesItem): string {
    if (item.checking) {
      return '正在核对最新分集…';
    }
    if (item.disabled) {
      return '来源已停用，当前暂无更多分集记录。';
    }
    if (item.reference) {
      return item.library !== undefined
        ? '该榜单仅提供推荐与进度，当前暂无匹配的本地分集。'
        : '该榜单仅提供推荐与进度，未列出逐集清单。';
    }
    if (!this.active()) {
      return '已暂停来源核对，已有记录与本地片源不受影响。';
    }
    if (!this.canManage()) {
      return item.following ? '服务器将定时核对这部剧的更新。' : '追更后将由服务器定时核对更新。';
    }
    return '暂未列出具体分集。';
  }

  private itemKey(it: SeriesItem): string {
    return `${it.key}-${it.revision}-${it.rank}-${it.reported}-${it.complete ? 1 : 0}-${it.following ? 1 : 0}-${it.checking ? 1 : 0}-${it.disabled ? 1 : 0}-${it.same_title.length}-${it.new_numbers.join('.')}-${it.episodes.length}-${it.status}-${it.checked_at}-${it.warning.length}-${it.notice.length}-${it.poster_url}-${libraryFingerprint(it.library)}-${this.sessionEpoch}`;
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

  @Builder
  Action(label: string, lit: boolean, enabled: boolean, run: () => void) {
    Text(label).fontSize(12).fontWeight(lit ? FontWeight.Medium : FontWeight.Normal)
      .fontColor(lit ? Theme.ACCENT_INK : Theme.TEXT).textAlign(TextAlign.Center)
      .constraintSize({ minHeight: 38, maxWidth: '100%' }).padding({ left: 12, right: 12, top: 7, bottom: 7 })
      .backgroundColor(lit ? Theme.ACCENT_SOFT : Theme.CARD_HI).borderRadius(Theme.R_PILL)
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
  LibrarySummaryRow(lib: DramaLibraryInfo) {
    DramaLibraryBadges({
      state: lib.state,
      summary: lib.summary,
      missing: lib.missing,
      localCount: computeLibraryStats(lib).localCount,
      onlineCount: computeLibraryStats(lib).onlineCount,
      offlineCount: computeLibraryStats(lib).offlineCount,
      missingCount: computeLibraryStats(lib).missingCount
    })
  }

  @Builder
  RowCard(item: SeriesItem) {
    Column({ space: 8 }) {
      Row({ space: 10 }) {
        DramaPoster({
          url: item.poster_url,
          title: item.title,
          rank: item.rank,
          posterWidth: 72,
          posterHeight: 102
        })
        Column({ space: 5 }) {
          Text(item.title)
            .fontWeight(FontWeight.Bold)
            .fontSize(15)
            .fontColor(Theme.TEXT)
            .lineHeight(21)
            .maxLines(this.expanded === item.key ? 4 : 2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')

          Text(this.sourceProgress(item))
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
            .lineHeight(17)
            .width('100%')

          if (item.library !== undefined) {
            this.LibrarySummaryRow(item.library)
          }

          if (item.following || item.new_numbers.length > 0) {
            Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
              if (item.following) {
                Text('已追更')
                  .fontSize(10.5)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.ACCENT_INK)
                  .padding({ left: 7, right: 7, top: 2.5, bottom: 2.5 })
                  .backgroundColor(Theme.accentAlpha(0.16))
                  .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                  .borderRadius(Theme.R_PILL)
                  .margin({ right: 6, bottom: 4 })
              }
              if (item.new_numbers.length > 0) {
                Text(this.newReminderText(item))
                  .fontSize(10.5)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.ACCENT_INK)
                  .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 })
                  .backgroundColor(Theme.ACCENT_SOFT)
                  .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
                  .borderRadius(Theme.R_PILL)
                  .maxLines(2)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                  .constraintSize({ maxWidth: '100%' })
                  .margin({ right: 6, bottom: 4 })
              }
            }
            .width('100%')
          }

          if (item.warning.length > 0) {
            Text(item.warning)
              .fontSize(11.5)
              .fontColor(Theme.GOLD)
              .lineHeight(16.5)
              .maxLines(this.expanded === item.key ? 6 : 2)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .width('100%')
          } else if (item.notice.length > 0 && !item.checking) {
            Text(item.notice)
              .fontSize(11.5)
              .fontColor(Theme.ACCENT_INK)
              .lineHeight(16.5)
              .maxLines(this.expanded === item.key ? 6 : 2)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .width('100%')
          }
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)
      }
      .width('100%')
      .alignItems(VerticalAlign.Top)
      .onClick(() => { this.expand(item); })

      Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
        this.Action(
          this.expanded === item.key ? '收起分集 ▴' : '展开分集 ▾',
          false,
          true,
          () => { this.expand(item); }
        )
        if (!item.reference || item.following) {
          this.Action(
            item.following ? '取消追更' : '追更',
            !item.following,
            !this.busy && ((this.active() && !item.disabled) || item.following),
            () => { this.load('/follow', { key: item.key, enabled: !item.following }); }
          )
        }
      }.width('100%')

      if (this.expanded === item.key) {
        Divider().color(Theme.STROKE)
        if (item.checked_at.length > 0 || item.disabled) {
          this.Info(
            (item.checked_at.length > 0 ? `上次核对 ${stamp(item.checked_at)}` : '') +
            (item.disabled ? `${item.checked_at.length > 0 ? ' · ' : ''}来源已停用，可查看本地分集` : '')
          )
        }

        DramaEpisodePanel({
          library: item.library,
          legacyNumbers: this.episodeNumbers(item),
          newNumbers: item.new_numbers,
          sourceDisabled: item.disabled,
          emptyHint: this.episodeEmptyHint(item),
          onOpenVersion: (ver: DramaLibraryVersion) => { this.openLocalVersion(ver); }
        })

        if (item.new_numbers.length > 0 || (!item.reference && this.active() && this.canManage() && !item.disabled)) {
          Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
            if (item.new_numbers.length > 0) {
              this.Action('标记这次已读', true, !item.checking && !this.busy,
                () => { this.load('/seen', { key: item.key, revision: item.revision }); })
            }
            if (!item.reference && this.active() && this.canManage() && !item.disabled) {
              this.Action(item.checking ? '核对中' : '重新核对',
                false, !item.checking && !this.busy, () => {
                  if (this.directory?.supports_repair) { this.load('/repair', { key: item.key }); }
                  else { this.load('/episodes', { key: item.key, refresh: true }); }
                })
            }
          }.width('100%')
        }

        if (item.new_numbers.length > 0) {
          this.Info('标记已读仅清除本次新集提醒，不影响观看记录。', Theme.TEXT_FAINT)
        }

        if (this.alternativeSources(item).length > 0) {
          this.Info(`同名区分：其他来源（${this.alternativeSources(item).join('、')}）也有同名剧，各来源独立展示，不混片。`, Theme.TEXT_FAINT)
        }
      }
    }
    .alignItems(HorizontalAlign.Start)
    .width('100%')
    .padding(12)
    .borderRadius(Theme.R_CARD)
    .backgroundColor(Theme.CARD)
    .border({
      width: 0.75,
      color: item.new_numbers.length > 0
        ? Theme.ACCENT_INK
        : (this.expanded === item.key ? Theme.inkAlpha(0.48) : Theme.STROKE)
    })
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
          if (!this.active()) { this.Info(this.directory.active === null ? '还没有查询站外目录。' : '站外更新已暂停，保留上次结果，本地片源不受影响。') }
          if (this.canManage()) {
            this.Info('仅采集公开剧目与更新进度，追更后约每 4 小时核对。开关影响全服，个人追更各自可见。')
            if (this.settings && this.directory.supports_site_rules) {
              this.Action('站点规则', false, !this.busy, () => { this.editSite(); })
            }
            this.Action(this.active() ? '暂停全服站外更新' : this.directory.active === null ? '查看站外新剧' : '恢复全服站外更新',
              true, !this.busy, () => { this.settings = false; this.load('/setting', { enabled: !this.active() }); })
          } else {
            this.Info('请管理员开启站外更新。')
          }
        }
        this.Info(this.tab === 2 ? '黄果仅提供推荐与更新进度，展开可查看本地已收录分集。'
          : this.tab === 1 ? '有新集提醒的剧目优先显示，标记已读仅清提醒、不是观看记录。'
          : '外站仅提供剧目更新进度，展开后可直接播放本地已收录分集。')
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
          }, (it: SeriesItem) => this.itemKey(it))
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
    }
    .width('100%')
    .layoutWeight(this.manual ? 0 : 1)
    .id(`drama-catalog-${this.themeEpoch}-${this.sessionEpoch}`)
    .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
  }
}
