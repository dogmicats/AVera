import { router } from '@kit.ArkUI';
import { pasteboard } from '@kit.BasicServicesKit';
import { setPageFullScreen } from '../common/PageFullscreen';
import { httpGet, httpPost } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { DetailParams } from '../common/Types';
import { GlassBack, PageTitle } from '../view/GlassKit';
import { RadarShelf } from './RadarShelf';

interface RadarFollow {
  actor_id: number;
  actor_name: string;
  added_at: string;
  last_sync: string;
  last_attempt?: string;
  last_status?: string;
  last_error?: string;
  last_fetched?: number;
  last_added?: number;
  owned_count: number;
  total_count: number;
  missing_count?: number;
}

interface RadarMatch {
  kind: string;
  target_value: string;
}

interface RadarItem {
  coverRevision?: number;
  matches?: RadarMatch[];
  kind?: string;
  number: string;
  actor_id: number;
  actor_name: string;
  title: string;
  release_date: string;
  runtime: number;
  noise_reason: string;
  state: string;
  owned: boolean;
  bucket: string;
  cover: string;
  cover_alternatives?: string[];
  stills: string[];
  source: string;
}
interface CoverTrial {
  winner: string;
  manual: boolean;
  retryable: Set<string>;
  previous?: string[];
}
interface CoverDecodeEvent {
  width: number;
  height: number;
  componentWidth: number;
  componentHeight: number;
  loadingStatus: number;
  contentWidth: number;
  contentHeight: number;
  contentOffsetX: number;
  contentOffsetY: number;
}

interface CoverRecoveryReq { actor: string; number: string; }
interface CoverRecoveryResp { ok?: boolean; cover_alternatives?: string[]; }

interface RadarSyncState {
  running: boolean;
  current_actor: string;
  done: number;
  total: number;
  fetched_total: number;
  failed_actors: number;
  last_finished_at: string;
  last_status: string;
  last_message: string;
  last_error: string;
}

interface RadarProviderHealth {
  provider: string;
  fail_count: number;
  in_cooldown: boolean;
  cooldown_mins: number;
  last_error: string;
}

interface RadarTabCounts {
  all?: number;
  upcoming?: number;
  missing_new?: number;
  missing_old?: number;
  wanted?: number;
}

interface RadarResp {
  ok: boolean;
  syncing: boolean;
  sync_state?: RadarSyncState;
  follows: RadarFollow[];
  tab_counts?: RadarTabCounts;
  items: RadarItem[];
  noise_items: RadarItem[];
  noise_count: number;
  providers?: RadarProviderHealth[];
}

interface TabOpt {
  k: string;
  l: string;
}

const RADAR_TABS: TabOpt[] = [
  { k: 'all', l: '全部缺片' },
  { k: 'upcoming', l: '待发布新作' },
  { k: 'missing_new', l: '近期新作' },
  { k: 'missing_old', l: '旧作补全' },
  { k: 'wanted', l: '想看' }
];

interface CatalogueWork {
  number?: string;
  title?: string;
  release_date?: string;
  released?: string;
  owned?: boolean;
  metadata_id?: number;
  poster?: string;
  cover?: string;
}

interface CatalogueResp {
  items?: CatalogueWork[];
  total?: number;
  matched?: number;
  owned_count?: number;
  missing_count?: number;
}

@Component
struct RadarCoverImage {
  @Prop src: string = '';
  @Prop spare: string = '';
  onOk: (src: string) => void = (_src: string): void => {};
  onFail: (src: string) => void = (_src: string): void => {};
  @State private mounted: boolean = false;
  private alive: boolean = true;
  private gen: number = 0;
  aboutToDisappear(): void { this.alive = false; this.gen++; }
  private active(url: string, gen: number): boolean { return this.alive && this.mounted && gen === this.gen && url.length > 0 && (url === this.src || url === this.spare); }
  private okCb(url: string): (event?: CoverDecodeEvent) => void {
    const g: number = this.gen;
    return (event?: CoverDecodeEvent): void => {
      // Status 0 means bytes arrived. Only status 1 confirms a decoded image.
      if (!this.active(url, g) || event === undefined || event.loadingStatus !== 1) { return; }
      if (event.width > 0 && event.height > 0) { this.onOk(url); } else { this.onFail(url); }
    };
  }
  private errCb(url: string): () => void { const g: number = this.gen; return (): void => { if (this.active(url, g)) { this.onFail(url); } }; }
  build() {
    Stack() {
      if (this.mounted && this.spare.length > 0 && this.spare !== this.src) {
        Image(this.spare).width('100%').aspectRatio(1.48).objectFit(ImageFit.Cover).onComplete(this.okCb(this.spare)).onError(this.errCb(this.spare))
      }
      if (this.mounted && this.src.length > 0) {
        Image(this.src).width('100%').aspectRatio(1.48).objectFit(ImageFit.Cover).onComplete(this.okCb(this.src)).onError(this.errCb(this.src))
      }
    }
    .width('100%').aspectRatio(1.48).backgroundColor(Theme.BG_RAISED)
    .onVisibleAreaChange([0.0, 0.01], (_isVisible: boolean, ratio: number): void => {
      const vis: boolean = ratio > 0;
      if (this.mounted !== vis) { this.gen++; this.mounted = vis; }
    })
  }
}

/**
 * 零配置多源演员发售雷达（影院画报浏览版）：
 *  - 多页完整履历扫描（AVBase 结构化 JSON + JavDB 直连 ID），准确统计已入库与缺片进度；
 *  - 2 列沉浸画报网格：高清封面为主视觉，左上角发光状态徽章、右下角发售日与片长，底部极简操作条；
 *  - 实时同步状态与失败诊断横幅：正常时自动收为极细一行，同步中或异常时自动展开。
 */
@Entry
@Component
struct RadarPage {
  @State loading: boolean = true;
  @State syncing: boolean = false;
  @State loadError: boolean = false;
  @State unauthenticated: boolean = false;
  @State syncState: RadarSyncState | undefined = undefined;
  @State tab: string = 'all';
  @State actorId: number = 0;
  @State selectedKey: string = '';
  @State syncScope: string = '';
  @State follows: RadarFollow[] = [];
  @State showCatalogue: boolean = false;
  @State catalogueActor: string = '';
  @State catalogueView: string = 'all';
  @State catalogueItems: CatalogueWork[] = [];
  @State catalogueTotal: number = 0;
  @State catalogueMatched: number = 0;
  @State catalogueHasMore: boolean = false;
  @State catalogueLoading: boolean = false;
  @State catalogueLoadingMore: boolean = false;
  @State catalogueError: string = '';
  @State tabCounts: RadarTabCounts = {};
  @State items: RadarItem[] = [];
  @State noiseItems: RadarItem[] = [];
  @State noiseCount: number = 0;
  @State failedCovers: string[] = [];
  // Preserve reactive invalidation while avoiding one linear scan per candidate per card.
  private nextCoverRevision: number = 0;
  private activeCoverVersions: Set<number> = new Set<number>();
  private failedIndex: Set<string> = new Set<string>();
  private coverTrials: Map<number, CoverTrial> = new Map<number, CoverTrial>();
  private recovering: Map<string, string[]> = new Map<string, string[]>();
  private attemptedSources: Map<string, string[]> = new Map<string, string[]>();
  @State coverRecoveryRev: number = 0;
  private catalogueSeq: number = 0;
  private catalogueSession: AccountSession | null = null;
  private coverRecoveryGen: number = 0;
  private recoveredCovers: Map<string, string[]> = new Map<string, string[]>();
  private coverRecoveryTried: string[] = [];
  @State showNoise: boolean = false;
  @State previewItem: RadarItem | undefined = undefined;
  @State showShelf: boolean = false;
  @State shelfBackTick: number = 0;
  @State shelfHostActive: boolean = false;
  @State toast: string = '';
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaUserName') @Watch('onAccountChanged') storeUserName: string = '';
  private pollTimer: number = -1;
  private toastTimer: number = -1;
  private reqSeq: number = 0;
  private pageActive: boolean = false;
  private hiddenByLifecycle: boolean = false;
  private boundSession: AccountSession | undefined = undefined;

  aboutToAppear(): void {
    setPageFullScreen(getContext(this), true);
    this.pageActive = true;
    this.shelfHostActive = true;
    this.hiddenByLifecycle = false;
    this.syncSession(true);
  }

  onPageShow(): void {
    const wasHidden: boolean = this.hiddenByLifecycle;
    this.hiddenByLifecycle = false;
    this.pageActive = true;
    this.shelfHostActive = true;
    if (this.syncSession(true) && wasHidden) {
      if (this.syncing || this.loading) { this.load(); }
      if (this.showCatalogue && this.catalogueSession !== null && !Store.I.isSessionCurrent(this.catalogueSession)) { this.closeCatalogue(); }
      else if (this.showCatalogue && (this.catalogueLoading || this.catalogueLoadingMore)) { this.fetchCatalogue(this.catalogueLoadingMore, true); }
    }
  }

  onPageHide(): void {
    this.hiddenByLifecycle = true;
    this.pageActive = false;
    this.shelfHostActive = false;
    this.stopPoll();
    if (this.toastTimer >= 0) { clearTimeout(this.toastTimer); this.toastTimer = -1; }
    this.reqSeq++;
  }

  onBackPress(): boolean {
    if (this.showShelf) {
      this.shelfBackTick++;
      return true;
    }
    if (this.previewItem !== undefined) {
      this.previewItem = undefined;
      return true;
    }
    if (this.showCatalogue) {
      this.closeCatalogue();
      return true;
    }
    return false;
  }

  aboutToDisappear(): void { this.pageActive = false; this.shelfHostActive = false; this.resetState(true, false); }
  private onAccountChanged(): void { this.syncSession(true); }

  private openShelf(): void {
    this.previewItem = undefined;
    this.showShelf = true;
  }

  private closeShelf(): void {
    this.showShelf = false;
  }

  private selectedFollowName(): string {
    for (let i = 0; i < this.follows.length; i++) {
      if (this.followKeyAt(i) === this.selectedKey) {
        return this.followName(this.follows[i]);
      }
    }
    return '';
  }

  private closeCatalogue(): void {
    this.catalogueSeq++; this.showCatalogue = false; this.catalogueLoading = false; this.catalogueLoadingMore = false; this.catalogueSession = null;
    this.catalogueActor = ''; this.catalogueView = 'all'; this.catalogueItems = [];
    this.catalogueTotal = 0; this.catalogueMatched = 0; this.catalogueHasMore = false; this.catalogueError = '';
  }
  private async openCatalogue(name: string, view: string = 'all'): Promise<void> {
    if (name.length === 0 || !this.pageActive) { return; }
    this.catalogueActor = name; this.catalogueView = view; this.showCatalogue = true;
    await this.fetchCatalogue(false);
  }
  private async fetchCatalogue(append: boolean, resume: boolean = false): Promise<void> {
    if (this.catalogueActor.length === 0 || !this.pageActive || !this.showCatalogue) { return; }
    if (append && !resume && (this.catalogueLoading || this.catalogueLoadingMore || !this.catalogueHasMore)) { return; }
    if (append && this.catalogueSession !== null && !Store.I.isSessionCurrent(this.catalogueSession)) { this.closeCatalogue(); return; }
    const seq: number = ++this.catalogueSeq; const session: AccountSession = Store.I.captureSession();
    const offset: number = append ? this.catalogueItems.length : 0;
    this.catalogueError = '';
    if (!append) {
      this.catalogueSession = session; this.catalogueItems = []; this.catalogueTotal = 0;
      this.catalogueMatched = 0; this.catalogueHasMore = false; this.catalogueLoadingMore = false; this.catalogueLoading = true;
    } else { this.catalogueLoadingMore = true; }
    try {
      const url: string = `${Store.I.user}/api/v1/radar/catalogue?name=${encodeURIComponent(this.catalogueActor)}&view=${encodeURIComponent(this.catalogueView)}&offset=${offset}&limit=40`;
      const raw: string = await httpGet(url, Store.I.token);
      if (seq !== this.catalogueSeq || !this.showCatalogue || !this.pageActive || !Store.I.isSessionCurrent(session)) { return; }
      const data: CatalogueResp = JSON.parse(raw) as CatalogueResp;
      if (!Array.isArray(data.items)) { throw new Error('catalogue items missing'); }
      const page: CatalogueWork[] = data.items;
      const nextItems: CatalogueWork[] = append ? this.catalogueItems.concat(page) : page;
      const matched: number = data.matched !== undefined ? data.matched : (data.total !== undefined ? data.total : nextItems.length);
      this.catalogueItems = nextItems; this.catalogueMatched = matched;
      this.catalogueTotal = data.total !== undefined ? data.total : matched;
      this.catalogueHasMore = page.length > 0 && nextItems.length < matched;
    } catch (_err) {
      if (seq !== this.catalogueSeq || !this.showCatalogue || !this.pageActive || !Store.I.isSessionCurrent(session)) { return; }
      if (!append) { this.catalogueItems = []; this.catalogueTotal = 0; this.catalogueMatched = 0; this.catalogueHasMore = false; }
      this.catalogueError = append ? '加载更多失败，请重试' : '目录加载失败，请重试';
    } finally {
      if (seq === this.catalogueSeq && this.showCatalogue && this.pageActive && Store.I.isSessionCurrent(session)) {
        if (append) { this.catalogueLoadingMore = false; } else { this.catalogueLoading = false; }
      }
    }
  }

  private hasAccount(): boolean {
    const b: string = Store.I.user.trim();
    return Store.I.ready && (b.startsWith('http://') || b.startsWith('https://')) && Store.I.token.trim().length > 0;
  }

  private syncSession(reload: boolean): boolean {
    if (!this.hasAccount()) { this.resetState(true, true); return false; }
    if (this.boundSession === undefined || !Store.I.isSessionCurrent(this.boundSession)) {
      this.resetState(true, false);
      this.boundSession = Store.I.captureSession();
      if (reload) {
        this.loading = true;
        if (this.pageActive) { this.load(); }
      }
      return false;
    }
    return true;
  }

  private stopPoll(): void { if (this.pollTimer >= 0) { clearTimeout(this.pollTimer); this.pollTimer = -1; } }

  private resetState(clearFilters: boolean, noAccount: boolean): void {
    if (clearFilters) {
      this.reqSeq++;
      if (this.toastTimer >= 0) { clearTimeout(this.toastTimer); this.toastTimer = -1; }
      this.toast = ''; this.tab = 'all'; this.actorId = 0; this.selectedKey = '';
      this.loadError = false; this.unauthenticated = noAccount; this.loading = false;
      if (noAccount) { this.boundSession = undefined; }
    }
    this.stopPoll();
    this.syncing = false; this.syncScope = ''; this.syncState = undefined;
    this.follows = []; this.tabCounts = {}; this.items = []; this.noiseItems = [];
    this.noiseCount = 0; this.showNoise = false; this.previewItem = undefined; this.failedCovers = [];
    this.closeCatalogue();
    this.coverTrials.clear(); this.recovering.clear();
    this.activeCoverVersions.clear(); this.failedIndex.clear(); this.attemptedSources.clear();
    this.coverRecoveryGen++; this.recoveredCovers.clear(); this.coverRecoveryTried = []; this.coverRecoveryRev = 0;
  }

  private flash(msg: string): void {
    if (this.toastTimer >= 0) { clearTimeout(this.toastTimer); }
    this.toast = msg;
    this.toastTimer = setTimeout(() => { this.toast = ''; this.toastTimer = -1; }, 2200);
  }

  private isValidActorId(id: number): boolean {
    return typeof id === 'number' && isFinite(id) && Math.floor(id) === id && id > 0;
  }

  private followKeyIn(list: RadarFollow[], idx: number): string {
    if (idx < 0 || idx >= list.length) { return ''; }
    const f: RadarFollow = list[idx];
    // Each user has one follow per actor key. Unknown performers all share the numeric id 0.
    return `${this.isValidActorId(f.actor_id) ? f.actor_id : 0}:${f.actor_name || ''}:${f.added_at || ''}`;
  }

  private followKeyAt(idx: number): string { return this.followKeyIn(this.follows, idx); }

  private followName(f: RadarFollow): string {
    const n: string = (f.actor_name || '').trim();
    return n.length > 0 ? n : (this.isValidActorId(f.actor_id) ? `演员 #${Math.floor(f.actor_id)}` : '未关联演员');
  }

  private async load(): Promise<void> {
    if (!this.hasAccount()) { this.resetState(true, true); return; }
    const seq: number = ++this.reqSeq;
    const session: AccountSession = Store.I.captureSession();
    this.boundSession = session;
    this.unauthenticated = false;
    this.stopPoll();
    try {
      const reqId: number = this.isValidActorId(this.actorId) ? Math.floor(this.actorId) : 0;
      const qs: string = `?tab=${encodeURIComponent(this.tab)}` + (reqId > 0 ? `&actor_id=${reqId}` : '') + '&compact=1';
      const raw: string = await httpGet(`${Store.I.user}/api/user/radar${qs}`, Store.I.token);
      if (!this.pageActive || seq !== this.reqSeq) { return; }
      if (!this.hasAccount() || !Store.I.isSessionCurrent(session)) { this.resetState(true, !this.hasAccount()); return; }
      const data = JSON.parse(raw) as RadarResp;
      if (data === undefined || data === null || data.ok === false) { throw new Error('unavailable'); }
      const nextFollows: RadarFollow[] = Array.isArray(data.follows) ? data.follows : [];
      this.syncing = data.syncing === true || (data.sync_state !== undefined && data.sync_state.running === true);
      if (!this.syncing) { this.syncScope = ''; }
      this.syncState = data.sync_state;
      this.follows = nextFollows;
      if (this.selectedKey.length > 0) {
        let matched: boolean = false;
        for (let i = 0; i < nextFollows.length; i++) {
          if (this.followKeyIn(nextFollows, i) === this.selectedKey) {
            this.actorId = this.isValidActorId(nextFollows[i].actor_id) ? Math.floor(nextFollows[i].actor_id) : 0;
            matched = true;
            break;
          }
        }
        if (!matched) { this.selectedKey = ''; this.actorId = 0; }
      }
      this.tabCounts = data.tab_counts !== undefined ? data.tab_counts : {};
      this.replaceCoverItems(Array.isArray(data.items) ? data.items : [], Array.isArray(data.noise_items) ? data.noise_items : []);
      this.noiseCount = Math.max(0, Number(data.noise_count || 0));
      this.reconcileCovers();
    this.loadError = false;
      if (this.syncing && this.pageActive) {
        this.pollTimer = setTimeout(() => {
          if (this.pageActive && this.hasAccount() && Store.I.isSessionCurrent(session)) { this.load(); }
        }, 1800);
      }
    } catch (_e) {
      if (!this.pageActive || seq !== this.reqSeq) { return; }
      if (!this.hasAccount() || !Store.I.isSessionCurrent(session)) { this.resetState(true, !this.hasAccount()); return; }
      this.resetState(false, false);
      this.loadError = true;
    }
    if (this.pageActive && seq === this.reqSeq) { this.loading = false; }
  }

  private async triggerSync(mode: string = 'incremental'): Promise<void> {
    if (this.syncing || !this.hasAccount() || this.follows.length === 0) { return; }
    let targetId: number = 0;
    let scopeLabel: string = '全部关注';
    if (this.selectedKey.length > 0) {
      const sel: RadarFollow | undefined = this.selectedFollow();
      if (sel === undefined) { return; }
      if (!this.isValidActorId(sel.actor_id)) { this.flash('尚未关联本库演员，请切回「全部」统一更新'); return; }
      targetId = Math.floor(sel.actor_id);
      scopeLabel = this.followName(sel);
    }
    const session: AccountSession = Store.I.captureSession();
    this.syncing = true;
    this.syncScope = scopeLabel;
    try {
      const result: string = await httpPost(`${Store.I.user}/api/user/radar/sync`, Store.I.token,
        JSON.stringify({ actor_id: targetId, mode: mode }));
      if (!this.pageActive || !this.hasAccount() || !Store.I.isSessionCurrent(session)) { return; }
      const ack: RadarResp = JSON.parse(result) as RadarResp;
      if (!ack.ok) {
        this.syncing = false; this.syncScope = '';
        this.flash('未开始检查，请刷新关注后再试');
        this.load();
        return;
      }
      this.stopPoll();
      this.pollTimer = setTimeout(() => {
        if (this.pageActive && this.hasAccount() && Store.I.isSessionCurrent(session)) { this.load(); }
      }, 1100);
    } catch (_e) {
      if (!this.pageActive || !this.hasAccount() || !Store.I.isSessionCurrent(session)) { return; }
      this.syncing = false;
      this.syncScope = '';
      this.flash('服务暂不可用，请稍后重试');
    }
  }

  private isUnlinkedSelected(): boolean {
    const sel: RadarFollow | undefined = this.selectedFollow();
    return sel !== undefined && !this.isValidActorId(sel.actor_id);
  }

  private filterItems(src: RadarItem[]): RadarItem[] {
    if (!this.isUnlinkedSelected()) { return src; }
    const sel: RadarFollow | undefined = this.selectedFollow();
    const targetName: string = sel !== undefined ? (sel.actor_name || '').trim() : '';
    if (targetName.length === 0) { return []; }
    const out: RadarItem[] = [];
    for (let i = 0; i < src.length; i++) {
      // A merged card may list a different actor first, or match a keyword of the same name.
      const matches: RadarMatch[] = src[i].matches || [];
      if (matches.length > 0) {
        if (matches.some((m: RadarMatch) => m.kind === 'actor' && m.target_value.trim() === targetName)) {
          out.push(src[i]);
        }
      } else if ((!src[i].kind || src[i].kind === 'actor') && !this.isValidActorId(src[i].actor_id)
          && (src[i].actor_name || '').trim() === targetName) { out.push(src[i]); }
    }
    return out;
  }

  private visibleNoiseCount(): number {
    return this.isUnlinkedSelected() ? this.filterItems(this.noiseItems).length : this.noiseCount;
  }

  private tabCountOf(k: string): number {
    if (this.isUnlinkedSelected()) { return k === this.tab ? this.filterItems(this.items).length : 0; }
    if (k === 'all') { return Math.max(0, Number(this.tabCounts.all || 0)); }
    if (k === 'upcoming') { return Math.max(0, Number(this.tabCounts.upcoming || 0)); }
    if (k === 'missing_new') { return Math.max(0, Number(this.tabCounts.missing_new || 0)); }
    if (k === 'missing_old') { return Math.max(0, Number(this.tabCounts.missing_old || 0)); }
    if (k === 'wanted') { return Math.max(0, Number(this.tabCounts.wanted || 0)); }
    return 0;
  }

  private async setState(num: string, st: string): Promise<void> {
    if (!this.hasAccount()) { return; }
    const session: AccountSession = Store.I.captureSession();
    try {
      const result: string = await httpPost(`${Store.I.user}/api/user/radar/state`, Store.I.token,
        JSON.stringify({ number: num, state: st }));
      if (!this.pageActive || !this.hasAccount() || !Store.I.isSessionCurrent(session)) { return; }
      const ack: RadarResp = JSON.parse(result) as RadarResp;
      if (ack.ok === false) { this.flash('状态未改变，请刷新后再试'); return; }
      this.flash(st === 'wanted' ? '已加入想看' : (st === 'ignored' ? '已忽略' : (st === 'legit' ? '已还原为正片' : '已取消想看')));
      this.load();
    } catch (_e) {
      if (this.pageActive && this.hasAccount() && Store.I.isSessionCurrent(session)) { this.flash('状态更新失败，请稍后重试'); }
    }
  }

  private copyNumber(num: string): void {
    try {
      const data = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, num);
      pasteboard.getSystemPasteboard().setDataSync(data);
      this.flash(`已复制 ${num}`);
    } catch (e) {
      this.flash(`番号：${num}`);
    }
  }

  private bucketLabel(b: string): string {
    if (b === 'upcoming') {
      return '即将发售';
    }
    if (b === 'missing_new') {
      return '新作未收';
    }
    if (b === 'missing_old') {
      return '待补档';
    }
    return '已入库';
  }

  private bucketBg(b: string): string {
    if (b === 'upcoming') {
      return '#CC7C5CFF';
    }
    if (b === 'missing_new') {
      return '#CCFF4F8B';
    }
    return '#A612121A';
  }

  private selectedFollow(): RadarFollow | undefined {
    if (this.selectedKey.length === 0) { return undefined; }
    for (let i = 0; i < this.follows.length; i++) {
      if (this.followKeyAt(i) === this.selectedKey) { return this.follows[i]; }
    }
    return undefined;
  }

  private followKind(f: RadarFollow): string {
    const st: string = (f.last_status || '').trim().toLowerCase();
    const fetched: number = Math.max(0, Number(f.last_fetched || 0));
    const added: number = Math.max(0, Number(f.last_added || 0));
    if (st === 'never') { return 'never'; }
    if (st === 'error') { return (fetched > 0 || added > 0) ? 'partial' : 'error'; }
    if (st !== 'ok' && (f.last_sync || '').trim().length === 0 && (f.last_attempt || '').trim().length === 0 && fetched === 0 && added === 0) {
      return 'never';
    }
    return (fetched > 0 || added > 0) ? 'ok' : 'ok_zero';
  }

  private followResultText(f: RadarFollow): string {
    const fetched: number = Math.max(0, Number(f.last_fetched || 0));
    const added: number = Math.max(0, Number(f.last_added || 0));
    if (fetched > 0 && added > 0) { return `查到 ${fetched} 条，新增 ${added} 条`; }
    return fetched > 0 ? `查到 ${fetched} 条` : (added > 0 ? `新增 ${added} 条` : '查到 0 条');
  }

  private followCardSub(f: RadarFollow): string {
    const k: string = this.followKind(f);
    const pre: string = this.isValidActorId(f.actor_id) ? '' : '未关联 · ';
    const fetched: number = Math.max(0, Number(f.last_fetched || 0));
    const added: number = Math.max(0, Number(f.last_added || 0));
    if (k === 'never') { return `${pre}未检查`; }
    if (k === 'partial') { return `${pre}部分结果 ${fetched > 0 ? `${fetched}条` : `+${added}`}`; }
    if (k === 'error') { return `${pre}上次失败`; }
    if (k === 'ok_zero') { return `${pre}查到 0 条`; }
    return added > 0 ? `${pre}查到${fetched} 新增${added}` : `${pre}查到 ${fetched} 条`;
  }

  private fmtTime(raw: string | undefined): string {
    const s: string = (raw || '').trim();
    if (s.length === 0 || s.indexOf('://') >= 0) { return ''; }
    const ms: number = Date.parse(s.indexOf('T') >= 0 ? s : s.replace(' ', 'T'));
    if (!isNaN(ms)) {
      const d: Date = new Date(ms);
      const p = (n: number): string => n < 10 ? `0${n}` : `${n}`;
      return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
    }
    return s.length <= 19 ? s : s.substring(0, 16);
  }

  /** 返回 [never, partial, error, okZero] 数量 */
  private kindCounts(): number[] {
    const c: number[] = [0, 0, 0, 0];
    for (let i = 0; i < this.follows.length; i++) {
      const k: string = this.followKind(this.follows[i]);
      if (k === 'never') { c[0]++; } else if (k === 'partial') { c[1]++; }
      else if (k === 'error') { c[2]++; } else if (k === 'ok_zero') { c[3]++; }
    }
    return c;
  }

  private bannerTone(): string {
    if (this.syncing) { return 'syncing'; }
    const sel: RadarFollow | undefined = this.selectedFollow();
    if (sel !== undefined) { const k: string = this.followKind(sel); return (k === 'error' || k === 'partial') ? k : 'normal'; }
    const c: number[] = this.kindCounts();
    if (c[2] > 0) { return 'error'; }
    if (c[1] > 0) { return 'partial'; }
    if (this.syncState !== undefined && this.syncState.last_status === 'error') {
      return this.syncState.fetched_total > 0 ? 'partial' : 'error';
    }
    return 'normal';
  }

  private diagnosticSummary(): string {
    if (this.syncing) {
      if (this.syncState !== undefined && this.syncState.total > 0) {
        const cur: string = (this.syncState.current_actor || '').trim();
        return `正在检查（${this.syncState.done}/${this.syncState.total}）${cur.length > 0 ? ` · ${cur}` : ''}`;
      }
      return this.syncScope.length > 0 ? `正在检查：${this.syncScope}…` : '正在检查已关注演员…';
    }
    const sel: RadarFollow | undefined = this.selectedFollow();
    if (sel !== undefined) {
      const name: string = this.followName(sel);
      const k: string = this.followKind(sel);
      if (k === 'never') { return `${name}：已保存关注，尚未检查，可等待定时检查或手动更新`; }
      if (k === 'partial') { return `${name}：上次部分结果，${this.followResultText(sel)}`; }
      if (k === 'error') { return `${name}：上次检查失败，未查到结果`; }
      return `${name}：上次检查已完成，${this.followResultText(sel)}`;
    }
    const c: number[] = this.kindCounts();
    if (c[0] === this.follows.length) { return `已关注 ${this.follows.length} 位 · 尚未检查，可等待定时检查或手动更新`; }
    const parts: string[] = [`已关注 ${this.follows.length} 位`];
    if (c[1] > 0) { parts.push(`${c[1]} 位部分结果`); }
    if (c[2] > 0) { parts.push(`${c[2]} 位失败`); }
    if (c[0] > 0) { parts.push(`${c[0]} 位未检查`); }
    if (c[1] === 0 && c[2] === 0 && c[0] === 0) { parts.push(c[3] === this.follows.length ? '上次均查到 0 条' : '均已检查'); }
    return parts.join(' · ');
  }

  private diagnosticDetail(): string {
    if (this.syncing) { return ''; }
    const sel: RadarFollow | undefined = this.selectedFollow();
    if (sel !== undefined) {
      const k: string = this.followKind(sel);
      const parts: string[] = [`已拥有 ${Math.max(0, sel.owned_count)}/${Math.max(0, sel.total_count)}`];
      const attemptT: string = this.fmtTime(sel.last_attempt);
      const syncT: string = this.fmtTime(sel.last_sync);
      if (attemptT.length > 0 && (attemptT !== syncT || k === 'error' || k === 'partial')) { parts.push(`最近尝试 ${attemptT}`); }
      if (syncT.length > 0) { parts.push(`上次完整成功 ${syncT}`); }
      if (!this.isValidActorId(sel.actor_id)) { parts.push('未关联本库，暂不可单查'); }
      return parts.join(' · ');
    }
    const parts: string[] = [];
    if (this.syncState !== undefined) {
      const st: string = (this.syncState.last_status || '').trim().toLowerCase();
      const fin: string = this.fmtTime(this.syncState.last_finished_at);
      if (st !== 'never' && (st === 'ok' || st === 'error' || fin.length > 0)) {
        const sc: string = this.syncState.total === 1 ? '上次仅查 1 位' : (this.syncState.total > 1 ? `上次检查 ${this.syncState.total} 位` : '上次检查');
        const ft: number = Math.max(0, Number(this.syncState.fetched_total || 0));
        parts.push(st === 'error' ? (ft > 0 ? `${sc}部分结果，查到 ${ft} 条` : `${sc}失败`) : `${sc}完成，查到 ${ft} 条`);
        if (fin.length > 0) { parts.push(fin); }
      }
    }
    parts.push(`当前筛选 ${this.filterItems(this.items).length} 条`);
    return parts.join(' · ');
  }

  private emptyItemsHint(): string {
    if (this.syncing) { return '正在检查中，请稍候…'; }
    const sel: RadarFollow | undefined = this.selectedFollow();
    if (sel !== undefined) {
      const k: string = this.followKind(sel);
      if (k === 'never') {
        return this.isValidActorId(sel.actor_id) ? '该演员尚未检查，等待定时检查或手动更新' : '该演员尚未关联本库且未检查，可切回「全部」统一更新';
      }
      if (k === 'partial') { return '上次仅获取部分结果，当前筛选下暂无展示条目'; }
      if (k === 'error') { return '上次检查失败，暂未获取到可展示条目'; }
      if (k === 'ok_zero') { return '上次检查已完成，查到 0 条'; }
      return this.visibleNoiseCount() > 0 ? '当前筛选下暂无条目（下方有已过滤条目）' : '当前筛选下暂无条目';
    }
    const c: number[] = this.kindCounts();
    if (c[0] === this.follows.length) { return '已保存关注，尚未检查，等待定时检查或手动更新'; }
    if (c[2] > 0 && c[1] === 0 && c[2] + c[0] === this.follows.length) { return '上次检查失败，暂未获取到可展示条目'; }
    if (c[1] > 0) { return '上次检查有部分结果，当前筛选下暂无展示条目'; }
    if (c[3] === this.follows.length) { return '上次检查已完成，均查到 0 条'; }
    return this.visibleNoiseCount() > 0 ? '当前筛选下暂无条目（下方有已过滤条目）' : '当前筛选下暂无条目';
  }

  private progressPct(f: RadarFollow): number {
    return f.total_count <= 0 ? 0 : Math.min(100, Math.round((f.owned_count * 100) / f.total_count));
  }

  @Builder
  StatusBanner() {
    if (this.follows.length > 0) {
      if (this.bannerTone() !== 'normal') {
        Column() {
          Column({ space: 4 }) {
            Row({ space: 8 }) {
              if (this.syncing) {
                LoadingProgress().width(14).height(14).color(Theme.ACCENT)
              } else {
                Text('!').fontSize(11).fontWeight(FontWeight.Bold)
                  .fontColor(this.bannerTone() === 'partial' ? Theme.GOLD : Theme.DANGER)
              }
              Text(this.diagnosticSummary()).fontSize(11.5)
                .fontColor(this.syncing ? Theme.TEXT : (this.bannerTone() === 'partial' ? Theme.GOLD : Theme.TEXT))
                .layoutWeight(1).maxLines(3).textOverflow({ overflow: TextOverflow.Ellipsis })
              if (!this.syncing && this.bannerTone() === 'error') {
                Text('配置代理 ›').fontSize(11).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT_INK)
                  .padding({ left: 8, right: 8, top: 4, bottom: 4 }).backgroundColor(Theme.STROKE_HI)
                  .borderRadius(9).flexShrink(0)
                  .onClick(() => { router.pushUrl({ url: 'pages/SettingsAiPage' }); })
              }
            }.width('100%').alignItems(VerticalAlign.Center)
            if (this.diagnosticDetail().length > 0) {
              Text(this.diagnosticDetail()).fontSize(10.5).fontColor(Theme.TEXT_DIM)
                .width('100%').maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
            }
          }
          .width('100%').padding({ left: 12, right: 12, top: 8, bottom: 8 }).borderRadius(12)
          .backgroundColor(this.syncing ? Theme.accentAlpha(0.12) : (this.bannerTone() === 'partial' ? Theme.alphaOf(Theme.GOLD, 0.14) : Theme.alphaOf(Theme.DANGER, 0.14)))
          .border({ width: 0.6, color: this.syncing ? Theme.inkAlpha(0.4) : (this.bannerTone() === 'partial' ? Theme.alphaOf(Theme.GOLD, 0.4) : Theme.alphaOf(Theme.DANGER, 0.3)) })
        }.width('100%').padding({ left: 14, right: 14, bottom: 8 })
      } else {
        Column({ space: 2 }) {
          Row({ space: 6 }) {
            Text('✦').fontSize(10).fontColor(Theme.ACCENT_INK)
            Text(this.diagnosticSummary()).fontSize(11).fontColor(Theme.TEXT_DIM)
              .layoutWeight(1).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
          }.width('100%').alignItems(VerticalAlign.Top)
          if (this.diagnosticDetail().length > 0) {
            Text(this.diagnosticDetail()).fontSize(10).fontColor(Theme.TEXT_FAINT)
              .width('100%').padding({ left: 16 }).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
          }
        }.width('100%').padding({ left: 16, right: 16, bottom: 6 })
      }
    }
  }

  @Builder
  EmptyNotice(title: string, sub: string, retry: boolean) {
    Column({ space: 10 }) {
      Text(title).fontSize(14).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
      Text(sub).fontSize(12).fontColor(Theme.TEXT_DIM).textAlign(TextAlign.Center).padding({ left: 24, right: 24 })
      if (retry) {
        Text('重新加载').fontSize(12).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT_INK)
          .padding({ left: 16, right: 16, top: 8, bottom: 8 }).backgroundColor(Theme.accentAlpha(0.18))
          .border({ width: 0.6, color: Theme.inkAlpha(0.38) }).borderRadius(14)
          .onClick(() => { this.loadError = false; this.loading = true; this.load(); })
      }
    }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
  }

  private imgUrl(raw: string): string {
    const s: string = raw ? raw.trim() : '';
    return s.length > 0 ? Store.I.imgPlain(s) : '';
  }
  private sourceCovers(it: RadarItem): string[] {
    const rawList: string[] = [it.cover];
    if (it.cover_alternatives) { for (let i: number = 0; i < it.cover_alternatives.length; i++) { rawList.push(it.cover_alternatives[i]); } }
    if (it.stills) { for (let i: number = 0; i < it.stills.length; i++) { rawList.push(it.stills[i]); } }
    return rawList;
  }
  private coverCandidates(it: RadarItem): string[] {
    const rawList: string[] = this.sourceCovers(it);
    const extra: string[] | undefined = this.coverRecoveryRev > 0 ? this.recoveredCovers.get(this.coverKey(it)) : undefined;
    const trial: CoverTrial | undefined = it.coverRevision !== undefined ? this.coverTrials.get(it.coverRevision) : undefined;
    if (trial !== undefined && trial.manual && extra !== undefined && extra !== trial.previous) {
      // Do not queue an untried, freshly signed source behind 11 failed originals.
      return extra.concat(rawList, trial.previous !== undefined ? trial.previous : []);
    }
    return extra !== undefined ? rawList.concat(extra) : rawList;
  }
  // ArkUI retains the original ForEach binding when its key is unchanged.
  // Use a local revision, never the signed URL itself, as part of that key.
  private replaceCoverItems(items: RadarItem[], noise: RadarItem[]): void {
    const previous: Map<string, RadarItem> = new Map<string, RadarItem>();
    this.items.concat(this.noiseItems).forEach((it: RadarItem) => {
      previous.set(this.coverKey(it) || it.number, it);
    });
    const previewKey: string = this.previewItem !== undefined ? this.coverKey(this.previewItem) : '';
    this.activeCoverVersions.clear();
    items.concat(noise).forEach((it: RadarItem) => {
      const key: string = this.coverKey(it);
      const old: RadarItem | undefined = previous.get(key || it.number);
      previous.delete(key || it.number);
      let revision: number = 0;
      if (old !== undefined && old.coverRevision !== undefined && old.number === it.number) {
        const before: string[] = this.sourceCovers(old);
        const after: string[] = this.sourceCovers(it);
        if (before.length === after.length && after.every((raw: string, i: number) => raw === before[i])) {
          revision = old.coverRevision;
        }
      }
      if (revision === 0) { revision = ++this.nextCoverRevision; }
      it.coverRevision = revision;
      this.activeCoverVersions.add(revision);
      if (key.length > 0 && key === previewKey && this.previewItem !== undefined &&
        this.previewItem.coverRevision !== revision) { this.previewItem = it; }
    });
    if (this.previewItem !== undefined && this.previewItem.coverRevision !== undefined) {
      this.activeCoverVersions.add(this.previewItem.coverRevision);
    }
    this.coverTrials.forEach((_trial: CoverTrial, revision: number) => {
      if (!this.activeCoverVersions.has(revision)) { this.coverTrials.delete(revision); }
    });
    this.items = items;
    this.noiseItems = noise;
  }
  // A renewed signature or a new source permits recovery again for this work.
  // A polling response with unchanged candidates must not restart failed URLs.
  private reconcileCovers(): void {
    if (this.failedCovers.length === 0 && this.coverRecoveryTried.length === 0) { return; }
    const visible: RadarItem[] = this.items.concat(this.noiseItems);
    if (this.previewItem !== undefined) { visible.push(this.previewItem); }
    const current: Set<string> = new Set<string>();
    const keep: Set<string> = new Set<string>();
    visible.forEach((item: RadarItem) => {
      const base: string[] = this.sourceCovers(item);
      base.forEach((raw: string) => { current.add(this.imgUrl(raw)); });
      const trial: CoverTrial | undefined = item.coverRevision !== undefined ? this.coverTrials.get(item.coverRevision) : undefined;
      if (trial !== undefined && trial.previous !== undefined) {
        trial.previous.forEach((raw: string) => { current.add(this.imgUrl(raw)); });
      }
      const key: string = this.coverKey(item);
      const tried: string[] | undefined = this.attemptedSources.get(key);
      if (tried !== undefined && base.length === tried.length &&
        base.every((raw: string, i: number) => raw === tried[i])) {
        keep.add(key);
        const extras: string[] | undefined = this.recoveredCovers.get(key);
        if (extras !== undefined) { extras.forEach((raw: string) => { current.add(this.imgUrl(raw)); }); }
      }
    });
    this.coverRecoveryTried = this.coverRecoveryTried.filter((key: string) => {
      if (keep.has(key)) { return true; }
      this.attemptedSources.delete(key);
      this.recovering.delete(key);
      this.recoveredCovers.delete(key);
      return false;
    });
    const retained: string[] = this.failedCovers.filter((url: string) => current.has(url));
    if (retained.length !== this.failedCovers.length) {
      this.failedIndex = new Set<string>(retained);
      this.failedCovers = retained;
    }
  }
  private pickCover(it: RadarItem): string {
    const rawList: string[] = this.coverCandidates(it);
    const trial: CoverTrial | undefined = it.coverRevision !== undefined ? this.coverTrials.get(it.coverRevision) : undefined;
    if (trial !== undefined && trial.winner.length > 0) { return trial.winner; }
    for (let i: number = 0; i < rawList.length; i++) {
      const u: string = this.imgUrl(rawList[i]);
      if (u.length > 0 && (this.failedCovers.length === 0 || !this.failedIndex.has(u) ||
        (trial !== undefined && trial.retryable.has(u)))) { return u; }
    }
    return '';
  }
  // The normal path only loads the primary. A failed primary (or deliberate
  // retry) enables one distinct spare, never a fan-out to the whole gallery.
  private spareCover(it: RadarItem): string {
    if (it.coverRevision === undefined) { return ''; }
    const trial: CoverTrial | undefined = this.coverTrials.get(it.coverRevision);
    if (trial === undefined || trial.winner.length > 0) { return ''; }
    const primary: string = this.pickCover(it);
    const candidates: string[] = this.coverCandidates(it);
    for (let i: number = 0; i < candidates.length; i++) {
      const url: string = this.imgUrl(candidates[i]);
      if (url.length > 0 && url !== primary && (!this.failedIndex.has(url) || trial.retryable.has(url))) { return url; }
    }
    return '';
  }
  private coverOkCb(item: RadarItem): (src: string) => void {
    const session: AccountSession | undefined = this.boundSession;
    const revision: number | undefined = item.coverRevision;
    const attempt: CoverTrial | undefined = revision !== undefined ? this.coverTrials.get(revision) : undefined;
    return (src: string): void => {
      if (revision === undefined || session === undefined || !this.pageActive ||
        !Store.I.isSessionCurrent(session) || !this.activeCoverVersions.has(revision) || src.length === 0) { return; }
      const trial: CoverTrial | undefined = this.coverTrials.get(revision);
      if (trial === undefined || (trial.manual && trial !== attempt) || trial.winner.length > 0) { return; }
      if (src !== this.pickCover(item) && src !== this.spareCover(item)) { return; }
      trial.winner = src;
      this.coverRecoveryRev++;
    };
  }
  private coverBusy(it: RadarItem): boolean {
    return this.coverRecoveryRev > 0 && this.recovering.has(this.coverKey(it));
  }
  private retryCover(it: RadarItem): void {
    const session: AccountSession | undefined = this.boundSession;
    const revision: number | undefined = it.coverRevision;
    if (session === undefined || revision === undefined || !Store.I.isSessionCurrent(session) ||
      !this.pageActive || !this.activeCoverVersions.has(revision) || this.coverBusy(it) || this.pickCover(it).length > 0) { return; }
    // Allow the exact sources of this revision only; no global failure reset.
    const urls: Set<string> = new Set<string>();
    const key: string = this.coverKey(it);
    const previous: string[] | undefined = this.recoveredCovers.get(key);
    const base: string[] = this.sourceCovers(it);
    if (previous !== undefined) { base.push(...previous); }
    base.forEach((raw: string) => { const url: string = this.imgUrl(raw); if (url.length > 0) { urls.add(url); } });
    this.coverTrials.set(revision, { winner: '', manual: true, retryable: urls, previous: previous });
    this.attemptedSources.delete(key);
    this.coverRecoveryTried = this.coverRecoveryTried.filter((v: string) => v !== key);
    this.coverRecoveryRev++;
    this.recoverCover(it, session, true);
  }
  private markCoverFailed(src: string): void {
    if (src.length === 0 || this.failedIndex.has(src)) { return; }
    this.failedIndex.add(src);
    this.failedCovers.push(src);
  }
  private workDate(cw: CatalogueWork): string {
    const primary: string = typeof cw.release_date === 'string' ? cw.release_date.trim() : '';
    return primary.length > 0 ? primary : (typeof cw.released === 'string' ? cw.released.trim() : '');
  }
  private pickStills(it: RadarItem): string[] {
    if (!Array.isArray(it.stills)) { return []; }
    const cover: string = this.pickCover(it);
    const out: string[] = [];
    for (let i: number = 0; i < it.stills.length; i++) {
      const u: string = this.imgUrl(it.stills[i]);
      if (u.length > 0 && u !== cover && (this.failedCovers.length === 0 || !this.failedIndex.has(u)) && out.indexOf(u) < 0) { out.push(u); }
    }
    return out;
  }
  private coverFailCb(item?: RadarItem): (src: string) => void {
    const session: AccountSession | undefined = this.boundSession;
    const revision: number | undefined = item !== undefined ? item.coverRevision : undefined;
    const attempt: CoverTrial | undefined = revision !== undefined ? this.coverTrials.get(revision) : undefined;
    return (src: string): void => {
      if (src.length === 0 || session === undefined || !this.pageActive || !Store.I.isSessionCurrent(session)) { return; }
      if (revision !== undefined) {
        if (!this.activeCoverVersions.has(revision)) { return; }
        let trial: CoverTrial | undefined = this.coverTrials.get(revision);
        if (trial === undefined) {
          trial = { winner: '', manual: false, retryable: new Set<string>() };
          this.coverTrials.set(revision, trial);
        }
        if (trial.manual && trial !== attempt) { return; }
        if (trial.winner.length > 0 && trial.winner !== src) { return; }
        trial.winner = '';
        if (trial.retryable.delete(src)) { this.coverRecoveryRev++; }
      }
      this.markCoverFailed(src);
      if (item !== undefined && this.pickCover(item).length === 0) { this.recoverCover(item, session); }
    };
  }
  private coverErrCb(src: string, item?: RadarItem): () => void {
    const fn: (failed: string) => void = this.coverFailCb(item);
    return (): void => { fn(src); };
  }
  private coverKey(it: RadarItem): string {
    const a: string = it.actor_name ? it.actor_name.trim() : '';
    const n: string = it.number ? it.number.trim() : '';
    return a.length > 0 && n.length > 0 ? `${a}\u0000${n}` : '';
  }
  private async recoverCover(it: RadarItem, session: AccountSession, manual: boolean = false): Promise<void> {
    const key: string = this.coverKey(it); if (key.length === 0 || this.attemptedSources.has(key)) { return; }
    const base: string[] = this.sourceCovers(it); const seen: string[] = [];
    for (let i: number = 0; i < base.length; i++) {
      const u: string = this.imgUrl(base[i]); if (u.length > 0 && seen.indexOf(u) < 0) { seen.push(u); }
    }
    if (seen.length === 0 && !manual) { return; }
    if (this.coverRecoveryTried.length >= 128) { const d: string | undefined = this.coverRecoveryTried.shift(); if (d !== undefined) { this.recoveredCovers.delete(d); this.attemptedSources.delete(d); this.recovering.delete(d); } }
    this.attemptedSources.set(key, base);
    this.recovering.set(key, base);
    this.coverRecoveryRev++;
    this.coverRecoveryTried.push(key); const gen: number = this.coverRecoveryGen; const req: CoverRecoveryReq = { actor: it.actor_name.trim(), number: it.number.trim() };
    try {
      const raw: string = await httpPost(`${Store.I.user}/api/user/radar/cover-recovery`, Store.I.token, JSON.stringify(req));
      if (gen !== this.coverRecoveryGen || !this.pageActive || !Store.I.isSessionCurrent(session) || this.attemptedSources.get(key) !== base) { return; }
      const data: CoverRecoveryResp = JSON.parse(raw) as CoverRecoveryResp; if (data.ok !== true || !Array.isArray(data.cover_alternatives)) { return; }
      const fresh: string[] = [];
      for (let i: number = 0; i < data.cover_alternatives.length && fresh.length < 8; i++) {
        const rawCand: string = data.cover_alternatives[i]; const cand: string = typeof rawCand === 'string' ? rawCand.trim() : '';
        if (!/^\/api\/v1\/media\/proxy\?[^\s\\#]+$/.test(cand)) { continue; }
        const full: string = this.imgUrl(cand);
        if (full.length > 0 && seen.indexOf(full) < 0 && !this.failedIndex.has(full)) { seen.push(full); fresh.push(cand); }
      }
      if (fresh.length > 0) { this.recoveredCovers.set(key, fresh); this.coverRecoveryRev++; }
    } catch (_err) {
      // The exhausted state remains visible. Do not loop on a failed provider.
      if (gen === this.coverRecoveryGen && this.pageActive && Store.I.isSessionCurrent(session)) {
        console.warn('[AVera] Radar image recovery unavailable');
      }
    } finally {
      if (this.recovering.get(key) === base) {
        this.recovering.delete(key);
        this.coverRecoveryRev++;
      }
    }
  }
  /** 双列画报级缺片卡片 */
  @Builder
  GalleryCard(it: RadarItem, isNoise: boolean) {
    Column({ space: 0 }) {
      Stack({ alignContent: Alignment.BottomStart }) {
        if (this.pickCover(it).length > 0) {
          RadarCoverImage({ src: this.pickCover(it), spare: this.spareCover(it), onOk: this.coverOkCb(it), onFail: this.coverFailCb(it) })
        } else {
          Column() {
            Text(this.coverCandidates(it).some((v: string) => !!v) ? it.number + ' · 图片暂时无法加载' : it.number)
              .fontSize(12)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT_FAINT)
            if (this.coverBusy(it)) {
              Text('正在找备用图').fontSize(11).fontColor(Theme.TEXT_FAINT).margin({ top: 8 })
            } else {
              Button('重试图片').fontSize(11).fontColor(Theme.TEXT_FAINT).backgroundColor(Color.Transparent)
                .border({ width: 1, color: Theme.TEXT_FAINT, radius: 13 }).height(26).padding({ left: 10, right: 10 }).margin({ top: 8 })
                .onTouch((e: TouchEvent): void => { e.stopPropagation(); })
                .onClick((): void => { this.retryCover(it); })
            }
          }
          .width('100%')
          .aspectRatio(1.48)
          .backgroundColor(Theme.BG_RAISED)
          .justifyContent(FlexAlign.Center)
        }

        // 底部柔和渐暗
        Column()
          .width('100%')
          .height(52)
          .linearGradient({
            angle: 180,
            colors: [['#000B0B0F', 0], ['#D90B0B0F', 1]]
          })
          .hitTestBehavior(HitTestMode.None)

        // 左上角发光状态徽章
        Text(isNoise ? it.noise_reason : this.bucketLabel(it.bucket))
          .fontSize(9)
          .fontWeight(FontWeight.Medium)
          .fontColor(isNoise ? Theme.GOLD : '#FFFFFF')
          .padding({ left: 7, right: 7, top: 2.5, bottom: 2.5 })
          .backgroundColor(isNoise ? '#B3241C08' : this.bucketBg(it.bucket))
          .borderRadius(8)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .constraintSize({ maxWidth: '75%' })
          .position({ x: 7, y: 7 })

        // 右上角想看红心标记
        if (!isNoise && it.state === 'wanted') {
          Text('♥')
            .fontSize(11)
            .fontColor('#FF6B9D')
            .width(22)
            .height(22)
            .textAlign(TextAlign.Center)
            .backgroundColor('#A60B0B0F')
            .borderRadius(11)
            .position({ right: 7, y: 7 })
        }

        // 底部浮层：番号 + 发售日
        Row({ space: 6 }) {
          Text(it.number)
            .fontSize(11.5)
            .fontWeight(FontWeight.Bold)
            .fontColor('#FFFFFF')
            .fontFeature('"tnum" 1')
            .layoutWeight(1)
            .maxLines(1)
          if (it.release_date.length >= 7) {
            Text(it.release_date.substring(2))
              .fontSize(9.5)
              .fontColor('#CCFFFFFF')
              .fontFeature('"tnum" 1')
          }
        }
        .width('100%')
        .padding({ left: 8, right: 8, bottom: 6 })
      }
      .width('100%')
      .clip(true)
      .borderRadius({ topLeft: 13, topRight: 13 })

      // 卡片信息与极简操作底栏
      Column({ space: 6 }) {
        Text(it.title.length > 0 ? it.title : it.number)
          .fontSize(11.5)
          .fontColor(Theme.TEXT)
          .lineHeight(16)
          .maxLines(2)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
          .constraintSize({ minHeight: 32 })

        Row({ space: 4 }) {
          if (it.actor_name.length > 0 && this.selectedKey.length === 0) {
            Text(it.actor_name)
              .fontSize(9.5)
              .fontColor(Theme.TEXT_FAINT)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
          } else if (it.runtime > 0) {
            Text(`${it.runtime} 分钟`)
              .fontSize(9.5)
              .fontColor(Theme.TEXT_FAINT)
              .layoutWeight(1)
          } else {
            Blank()
          }
          if (it.stills.length > 0) {
            Text(`${it.stills.length} 图`)
              .fontSize(9)
              .fontColor(Theme.ACCENT_INK)
          }
        }
        .width('100%')

        Row({ space: 5 }) {
          if (isNoise) {
            Text('标为正片')
              .fontSize(10)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ON_ACCENT)
              .layoutWeight(1)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .textAlign(TextAlign.Center)
              .padding({ top: 5, bottom: 5 })
              .backgroundColor(Theme.ACCENT)
              .borderRadius(8)
              .onClick(() => { this.setState(it.number, 'legit'); })
          } else {
            Text(it.state === 'wanted' ? '♥ 想看' : '♡ 想看')
              .fontSize(10)
              .fontWeight(FontWeight.Medium)
              .fontColor(it.state === 'wanted' ? Theme.ON_ACCENT : Theme.TEXT)
              .layoutWeight(1)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .textAlign(TextAlign.Center)
              .padding({ top: 5, bottom: 5 })
              .backgroundColor(it.state === 'wanted' ? Theme.ACCENT : '#22FFFFFF')
              .borderRadius(8)
              .onClick(() => { this.setState(it.number, it.state === 'wanted' ? 'new' : 'wanted'); })
          }
          Text('复制')
            .fontSize(10)
            .fontColor(Theme.TEXT_DIM)
            .maxLines(1)
            .padding({ left: 7, right: 7, top: 5, bottom: 5 })
            .backgroundColor('#18FFFFFF')
            .borderRadius(8)
            .onClick(() => { this.copyNumber(it.number); })
          Text('✕')
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
            .maxLines(1)
            .padding({ left: 6, right: 6, top: 5, bottom: 5 })
            .backgroundColor('#12FFFFFF')
            .borderRadius(8)
            .onClick(() => { this.setState(it.number, 'ignored'); })
        }
        .width('100%')
      }
      .width('100%')
      .padding({ left: 9, right: 9, top: 8, bottom: 9 })
      .alignItems(HorizontalAlign.Start)
    }
    .width('48.5%')
    .margin({ bottom: 10 })
    .backgroundColor(Theme.CARD)
    .borderRadius(13)
    .border({ width: 0.6, color: it.state === 'wanted' ? Theme.inkAlpha(0.42) : '#1AFFFFFF' })
    .onClick(() => {
      this.previewItem = it;
    })
  }

  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      Column() {
        // 顶栏（窄屏与大字号自动换行，按范围适配按钮文案与校验）
        Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween, alignItems: ItemAlign.Center }) {
          Row({ space: 8 }) {
            GlassBack({ scrim: true })
            PageTitle({ text: '发售雷达', fs: 18 })
          }.alignItems(VerticalAlign.Center).margin({ top: 2, bottom: 2 })

          Row({ space: 6 }) {
            if (!this.unauthenticated && this.hasAccount()) {
              Text('订阅资料').fontSize(11).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT_DIM).maxLines(1)
                .padding({ left: 8, right: 8, top: 6, bottom: 6 }).backgroundColor(Theme.STROKE)
                .border({ width: 0.6, color: Theme.STROKE_HI }).borderRadius(14)
                .onClick(() => { this.openShelf(); })
            }
            if (!this.unauthenticated && !this.loadError && this.follows.length > 0) {
              if (!this.syncing && !this.isUnlinkedSelected()) {
                if (this.selectedKey.length > 0 && this.selectedFollowName().length > 0) {
                  Text('全部作品').fontSize(11).fontColor(Theme.ACCENT_INK).maxLines(1)
                    .padding({ left: 9, right: 9, top: 6, bottom: 6 }).backgroundColor(Theme.accentAlpha(0.16))
                    .border({ width: 0.6, color: Theme.inkAlpha(0.35) }).borderRadius(14)
                    .onClick(() => { this.openCatalogue(this.selectedFollowName(), 'all'); })
                }
                Text('全量').fontSize(11).fontColor(Theme.TEXT_DIM).maxLines(1)
                  .padding({ left: 9, right: 9, top: 6, bottom: 6 }).backgroundColor(Theme.STROKE)
                  .border({ width: 0.6, color: Theme.STROKE_HI }).borderRadius(14)
                  .onClick(() => { this.triggerSync('full'); })
              }
              Row({ space: 5 }) {
                if (this.syncing) { LoadingProgress().width(13).height(13).color(Theme.ACCENT_INK) }
                Text(this.syncing ? '检查中…' : (this.isUnlinkedSelected() ? '不可单查' : (this.selectedKey.length > 0 ? '更新当前' : '更新全部')))
                  .fontSize(11.5).fontWeight(FontWeight.Medium).maxLines(1)
                  .fontColor(this.isUnlinkedSelected() && !this.syncing ? Theme.TEXT_FAINT : Theme.ACCENT_INK)
              }
              .padding({ left: 10, right: 10, top: 6, bottom: 6 }).borderRadius(14)
              .backgroundColor(this.isUnlinkedSelected() && !this.syncing ? Theme.STROKE : Theme.accentAlpha(0.18))
              .border({ width: 0.6, color: this.isUnlinkedSelected() && !this.syncing ? Theme.STROKE : Theme.inkAlpha(0.38) })
              .onClick(() => { this.triggerSync('incremental'); })
            }
          }.alignItems(VerticalAlign.Center).margin({ top: 2, bottom: 2 })
        }.width('100%').padding({ left: 14, right: 14, top: this.topInset + 8, bottom: 6 })

        // 关注演员进度卡横滑带
        if (!this.unauthenticated && !this.loadError && this.follows.length > 0) {
          Scroll() {
            Row({ space: 8 }) {
              Column({ space: 2 }) {
                Text('全部追更').fontSize(11.5).fontWeight(FontWeight.Medium).maxLines(1)
                  .fontColor(this.selectedKey.length === 0 ? Theme.ON_ACCENT : Theme.TEXT)
                Text(`${this.follows.length} 位已关注`).fontSize(9.5).maxLines(1)
                  .fontColor(this.selectedKey.length === 0 ? Theme.ON_ACCENT : Theme.TEXT_FAINT)
              }
              .padding({ left: 12, right: 12, top: 7, bottom: 7 }).borderRadius(12).alignItems(HorizontalAlign.Start)
              .backgroundColor(this.selectedKey.length === 0 ? Theme.ACCENT : Theme.CARD)
              .border({ width: 0.6, color: this.selectedKey.length === 0 ? Theme.ACCENT : Theme.STROKE })
              .onClick(() => { this.previewItem = undefined; this.selectedKey = ''; this.actorId = 0; this.load(); })

              ForEach(this.follows, (f: RadarFollow, idx: number) => {
                Column({ space: 3 }) {
                  Row({ space: 5 }) {
                    if (this.followKind(f) === 'error' || this.followKind(f) === 'partial') {
                      Text('!').fontSize(10).fontWeight(FontWeight.Bold)
                        .fontColor(this.followKind(f) === 'partial' ? Theme.GOLD : Theme.DANGER)
                    }
                    Text(this.followName(f)).fontSize(11.5).fontWeight(FontWeight.Medium)
                      .fontColor(this.selectedKey === this.followKeyAt(idx) ? Theme.ON_ACCENT : Theme.TEXT)
                      .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).constraintSize({ maxWidth: 112 })
                    Text(f.missing_count !== undefined && f.missing_count >= 0
                      ? `已有 ${Math.max(0, f.owned_count)} · 缺 ${f.missing_count}`
                      : `${Math.max(0, f.owned_count)}/${Math.max(0, f.total_count)}`).fontSize(10)
                      .fontColor(this.selectedKey === this.followKeyAt(idx) ? Theme.ON_ACCENT : Theme.ACCENT_INK)
                      .fontFeature('"tnum" 1')
                  }
                  Text(this.followCardSub(f)).fontSize(9.5).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                    .constraintSize({ maxWidth: 164 })
                    .fontColor(this.selectedKey === this.followKeyAt(idx) ? Theme.ON_ACCENT
                      : (this.followKind(f) === 'error' ? Theme.TEXT : (this.followKind(f) === 'partial' ? Theme.GOLD : Theme.TEXT_FAINT)))
                  Stack({ alignContent: Alignment.Start }) {
                    Column().width(86).height(3).borderRadius(2)
                      .backgroundColor(this.selectedKey === this.followKeyAt(idx) ? '#40FFFFFF' : Theme.STROKE_HI)
                    Column().width(`${this.progressPct(f)}%`).height(3).borderRadius(2)
                      .backgroundColor(this.selectedKey === this.followKeyAt(idx) ? '#FFFFFF' : Theme.ACCENT)
                  }.width(86).height(3)
                }
                .padding({ left: 11, right: 11, top: 7, bottom: 7 }).borderRadius(12).alignItems(HorizontalAlign.Start)
                .backgroundColor(this.selectedKey === this.followKeyAt(idx) ? Theme.ACCENT : Theme.CARD)
                .border({ width: 0.6, color: this.selectedKey === this.followKeyAt(idx) ? Theme.ACCENT : Theme.STROKE })
                .onClick(() => {
                  this.previewItem = undefined;
                  this.selectedKey = this.followKeyAt(idx);
                  this.actorId = this.isValidActorId(f.actor_id) ? Math.floor(f.actor_id) : 0;
                  this.load();
                })
              }, (f: RadarFollow, idx: number) => `${this.followKeyAt(idx)}|${this.selectedKey === this.followKeyAt(idx) ? 1 : 0}|${f.owned_count}|${f.total_count}|${f.last_status || ''}|${f.last_fetched || 0}|${f.last_added || 0}|${f.last_attempt || ''}|${f.last_sync || ''}`)
            }.padding({ left: 14, right: 14, bottom: 8 })
          }.scrollable(ScrollDirection.Horizontal).scrollBar(BarState.Off).width('100%')
        }

        if (!this.unauthenticated && !this.loadError) {
          this.StatusBanner()
          Scroll() {
            Row({ space: 7 }) {
              ForEach(RADAR_TABS, (t: TabOpt) => {
                Text(this.tabCountOf(t.k) > 0 ? `${t.l} ${this.tabCountOf(t.k)}` : t.l)
                  .fontSize(11.5).fontWeight(this.tab === t.k ? FontWeight.Medium : FontWeight.Normal)
                  .fontColor(this.tab === t.k ? Theme.ACCENT_INK : Theme.TEXT_DIM).maxLines(1)
                  .padding({ left: 12, right: 12, top: 6, bottom: 6 }).borderRadius(13)
                  .backgroundColor(this.tab === t.k ? Theme.accentAlpha(0.18) : Theme.STROKE)
                  .border({ width: 0.6, color: this.tab === t.k ? Theme.inkAlpha(0.4) : Theme.STROKE })
                  .onClick(() => { this.previewItem = undefined; this.tab = t.k; this.load(); })
              }, (t: TabOpt) => `rtab-${t.k}-${this.tab}-${this.tabCountOf(t.k)}-${this.selectedKey}`)
            }.padding({ left: 14, right: 14, bottom: 10 })
          }.scrollable(ScrollDirection.Horizontal).scrollBar(BarState.Off).width('100%')
        }

        if (this.loading) {
          Column() {
            LoadingProgress().width(28).height(28).color(Theme.ACCENT)
          }
          .width('100%')
          .layoutWeight(1)
          .justifyContent(FlexAlign.Center)
        } else if (this.unauthenticated) {
          this.EmptyNotice('请先登录账号', '登录后可查看个人关注与更新状态', false)
        } else if (this.loadError) {
          this.EmptyNotice('服务暂不可用', '暂时无法获取追更列表，请稍后重试', true)
        } else if (this.follows.length === 0) {
          this.EmptyNotice('还没有开启追更的演员', '进入任意演员详情页点「+ 追更雷达」，保存关注后可定时检查或手动更新', false)
        } else {
          Scroll() {
            Column({ space: 10 }) {
              if (this.filterItems(this.items).length === 0) {
                Text(this.emptyItemsHint())
                  .fontSize(12)
                  .fontColor(Theme.TEXT_FAINT)
                  .width('100%')
                  .textAlign(TextAlign.Center)
                  .padding({ left: 16, right: 16, top: 40, bottom: 24 })
              } else {
                Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween }) {
                  ForEach(this.filterItems(this.items), (it: RadarItem) => {
                    this.GalleryCard(it, false)
                  }, (it: RadarItem) => `ri-${it.number}-${it.state}-${this.selectedKey.length === 0 ? 0 : 1}-${it.coverRevision}`)
                }
                .width('100%')
              }

              // 折叠区：已过滤的合集 / VR 噪音条目
              if (this.visibleNoiseCount() > 0) {
                Column({ space: 10 }) {
                  Row() {
                    Text(`已自动过滤 ${this.visibleNoiseCount()} 部合集 / VR（${this.showNoise ? '收起' : '展开核查'}）`)
                      .fontSize(11.5)
                      .fontColor(Theme.TEXT_DIM)
                      .layoutWeight(1)
                      .maxLines(2)
                    Text(this.showNoise ? '▴' : '▾')
                      .fontSize(12)
                      .fontColor(Theme.TEXT_FAINT)
                      .margin({ left: 6 })
                  }
                  .width('100%')
                  .padding({ left: 12, right: 12, top: 10, bottom: 10 })
                  .backgroundColor('#14FFFFFF')
                  .borderRadius(12)
                  .onClick(() => {
                    this.showNoise = !this.showNoise;
                  })

                  if (this.showNoise) {
                    Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween }) {
                      ForEach(this.filterItems(this.noiseItems), (it: RadarItem) => {
                        this.GalleryCard(it, true)
                      }, (it: RadarItem) => `rn-${it.number}-${it.state}-${this.selectedKey.length === 0 ? 0 : 1}-${it.coverRevision}`)
                    }
                    .width('100%')
                  }
                }
                .width('100%')
                .margin({ top: 4 })
              }

              Blank().height(36)
            }
            .width('100%')
            .padding({ left: 14, right: 14 })
          }
          .layoutWeight(1)
          .scrollBar(BarState.Off)
        }
      }
      .width('100%')
      .height('100%')

      // 作品画报预览弹层
      if (this.previewItem !== undefined) {
        Column() {
          Column({ space: 12 }) {
            Row({ space: 8 }) {
              Text(this.previewItem.number)
                .fontSize(16)
                .fontWeight(FontWeight.Bold)
                .fontColor(Theme.ACCENT_INK)
                .fontFeature('"tnum" 1')
              if (this.previewItem.release_date.length > 0) {
                Text(this.previewItem.release_date)
                  .fontSize(11)
                  .fontColor(Theme.TEXT_DIM)
                  .fontFeature('"tnum" 1')
              }
              if (this.previewItem.runtime > 0) {
                Text(`${this.previewItem.runtime}m`)
                  .fontSize(11)
                  .fontColor(Theme.TEXT_FAINT)
              }
              Blank()
              SymbolGlyph($r('sys.symbol.xmark'))
                .fontSize(15)
                .fontColor([Theme.TEXT_DIM])
                .onClick(() => { this.previewItem = undefined; })
            }.width('100%')

            if (this.previewItem && this.pickCover(this.previewItem).length > 0) {
              RadarCoverImage({ src: this.pickCover(this.previewItem), spare: this.spareCover(this.previewItem), onOk: this.coverOkCb(this.previewItem), onFail: this.coverFailCb(this.previewItem) })
                .width('100%').borderRadius(14).clip(true)
            } else {
              Column() {
                Text('封面未能加载').fontSize(12).fontColor(Theme.TEXT_FAINT)
                if (this.previewItem && this.coverBusy(this.previewItem)) {
                  Text('正在找备用图').fontSize(11).fontColor(Theme.TEXT_FAINT).margin({ top: 8 })
                } else if (this.previewItem) {
                  Button('重试图片').fontSize(11).fontColor(Theme.TEXT_FAINT).backgroundColor(Color.Transparent)
                    .border({ width: 1, color: Theme.TEXT_FAINT, radius: 13 }).height(26).padding({ left: 10, right: 10 }).margin({ top: 8 })
                    .onTouch((e: TouchEvent): void => { e.stopPropagation(); })
                    .onClick((): void => { if (this.previewItem) { this.retryCover(this.previewItem); } })
                }
              }.width('100%').aspectRatio(1.48).borderRadius(14).backgroundColor(Theme.BG_RAISED).justifyContent(FlexAlign.Center)
            }
            Text(this.previewItem.title)
              .fontSize(13)
              .fontColor(Theme.TEXT)
              .lineHeight(19.5)
              .width('100%')
            if (this.pickStills(this.previewItem).length > 0) {
              Scroll() {
                Row({ space: 8 }) {
                  ForEach(this.pickStills(this.previewItem), (u: string) => {
                    Image(u)
                      .width(156)
                      .height(98)
                      .objectFit(ImageFit.Cover)
                      .borderRadius(9)
                      .onError(this.coverErrCb(u))
                  }, (u: string) => `rst-${u}`)
                }
              }
              .scrollable(ScrollDirection.Horizontal)
              .scrollBar(BarState.Off)
              .width('100%')
            }
            Row({ space: 10 }) {
              Text(this.previewItem.state === 'wanted' ? '♥ 已标想看' : '♡ 加入想看')
                .fontSize(13)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ON_ACCENT)
                .layoutWeight(1)
                .textAlign(TextAlign.Center)
                .padding({ top: 11, bottom: 11 })
                .backgroundColor(Theme.ACCENT)
                .borderRadius(12)
                .onClick(() => {
                  const num = this.previewItem!.number;
                  const next = this.previewItem!.state === 'wanted' ? 'new' : 'wanted';
                  this.previewItem = undefined;
                  this.setState(num, next);
                })
              Text('复制番号')
                .fontSize(13)
                .fontColor(Theme.TEXT)
                .layoutWeight(1)
                .textAlign(TextAlign.Center)
                .padding({ top: 11, bottom: 11 })
                .backgroundColor('#24FFFFFF')
                .borderRadius(12)
                .onClick(() => {
                  this.copyNumber(this.previewItem!.number);
                })
            }.width('100%')
          }
          .width('100%')
          .padding(16)
          .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
          .backgroundColor('#EE111018')
          .borderRadius({ topLeft: 22, topRight: 22 })
          .border({ width: 0.75, color: '#2EFFFFFF' })
          .onClick(() => {})
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.End)
        .backgroundColor('#8C000000')
        .onClick(() => { this.previewItem = undefined; })
      }

      if (this.toast.length > 0) {
        Text(this.toast)
          .fontSize(12)
          .fontColor('#FFFFFF')
          .padding({ left: 16, right: 16, top: 9, bottom: 9 })
          .backgroundColor('#E614141C')
          .borderRadius(18)
          .margin({ bottom: 30 })
      }

      if (this.showCatalogue) {
        Column() {
          Blank()
          Column({ space: 10 }) {
            Row() {
              Column({ space: 2 }) {
                Text(`${this.catalogueActor} · 全部作品目录 (${this.catalogueTotal})`)
                  .fontSize(15).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT)
                Text('对比全网已知作品与库内已收清单')
                  .fontSize(11).fontColor(Theme.TEXT_DIM)
              }.alignItems(HorizontalAlign.Start).layoutWeight(1)
              Text('关闭').fontSize(13).fontColor(Theme.TEXT_DIM).onClick(() => { this.closeCatalogue(); })
            }.width('100%')

            Row({ space: 8 }) {
              ForEach(['all', 'missing', 'owned'], (v: string) => {
                Text(v === 'all' ? '全部' : (v === 'missing' ? '缺片' : '已有'))
                  .fontSize(12)
                  .fontColor(this.catalogueView === v ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .padding({ left: 12, right: 12, top: 5, bottom: 5 })
                  .backgroundColor(this.catalogueView === v ? Theme.ACCENT : Theme.CARD)
                  .borderRadius(10)
                  .onClick(() => { this.openCatalogue(this.catalogueActor, v); })
              }, (v: string) => `catv-${v}-${this.catalogueView}`)
            }.width('100%')

            if (this.catalogueLoading) {
              Column() { LoadingProgress().width(24).height(24).color(Theme.ACCENT) }
                .width('100%').height(140).justifyContent(FlexAlign.Center)
            } else if (this.catalogueItems.length === 0 && this.catalogueError.length > 0) {
              Column({ space: 10 }) {
                Text(this.catalogueError).fontSize(12.5).fontColor(Theme.TEXT_DIM)
                Text('重试').fontSize(12).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT).padding({ left: 14, right: 14, top: 6, bottom: 6 }).borderRadius(10).border({ width: 1, color: Theme.ACCENT }).onClick(() => { this.openCatalogue(this.catalogueActor, this.catalogueView); })
              }.width('100%').padding({ top: 24, bottom: 24 }).alignItems(HorizontalAlign.Center)
            } else if (this.catalogueItems.length === 0) {
              Text('暂无目录记录').fontSize(12.5).fontColor(Theme.TEXT_DIM).padding({ top: 24, bottom: 24 })
            } else {
              Scroll() {
                Column({ space: 7 }) {
                  ForEach(this.catalogueItems, (cw: CatalogueWork, idx: number) => {
                    Row({ space: 8 }) {
                      Column({ space: 2 }) {
                        Row({ space: 6 }) {
                          Text(cw.number || '未知番号').fontSize(12.5).fontWeight(FontWeight.Bold).fontColor(Theme.ACCENT_INK)
                          Text(cw.owned === true ? '已有' : '缺片')
                            .fontSize(10)
                            .fontColor(cw.owned === true ? '#9EF0C8' : '#FCD34D')
                            .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
                            .backgroundColor(cw.owned === true ? '#2234D399' : '#22F59E0B')
                            .borderRadius(6)
                          if (this.workDate(cw).length > 0) {
                            Text(this.workDate(cw)).fontSize(10).fontColor(Theme.TEXT_FAINT)
                          }
                        }
                        Text(cw.title || '').fontSize(12).fontColor(Theme.TEXT)
                          .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                      }.alignItems(HorizontalAlign.Start).layoutWeight(1)
                    }
                    .width('100%').padding(10).backgroundColor(Theme.CARD).borderRadius(10)
                    .onClick(() => {
                      if (cw.metadata_id !== undefined && cw.metadata_id > 0) {
                        this.closeCatalogue();
                        const dp: DetailParams = { id: cw.metadata_id };
                        router.pushUrl({ url: 'pages/DetailPage', params: dp });
                      }
                    })
                  }, (cw: CatalogueWork, idx: number) => `catw-${cw.number || idx}-${idx}`)
                  if (this.catalogueLoadingMore) {
                    Row({ space: 6 }) {
                      LoadingProgress().width(16).height(16).color(Theme.ACCENT)
                      Text('正在加载更多...').fontSize(12).fontColor(Theme.TEXT_DIM)
                    }.width('100%').justifyContent(FlexAlign.Center).padding({ top: 8, bottom: 4 })
                  } else if (this.catalogueError.length > 0) {
                    Row({ space: 10 }) {
                      Text(this.catalogueError).fontSize(12).fontColor(Theme.TEXT_DIM)
                      Text('重试').fontSize(12).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT).padding({ left: 10, right: 10, top: 4, bottom: 4 }).borderRadius(10).border({ width: 1, color: Theme.ACCENT }).onClick(() => { this.fetchCatalogue(true); })
                    }.width('100%').justifyContent(FlexAlign.Center).alignItems(VerticalAlign.Center).padding({ top: 8, bottom: 4 })
                  } else if (this.catalogueHasMore) {
                    Text(`加载更多 (${this.catalogueItems.length}/${this.catalogueMatched})`).fontSize(12).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT).padding({ left: 14, right: 14, top: 6, bottom: 6 }).borderRadius(10).border({ width: 1, color: Theme.ACCENT }).margin({ top: 4, bottom: 4 }).onClick(() => { this.fetchCatalogue(true); })
                  } else {
                    Text(`已加载全部 ${this.catalogueItems.length} 部`).fontSize(11).fontColor(Theme.TEXT_DIM).padding({ top: 6, bottom: 4 })
                  }
                }.width('100%')
              }.constraintSize({ maxHeight: 360 }).scrollBar(BarState.Off).width('100%')
            }
          }
          .width('100%').padding({ left: 16, right: 16, top: 16, bottom: 28 })
          .backgroundColor(Theme.BG_RAISED)
          .borderRadius({ topLeft: 20, topRight: 20 })
          .border({ width: { top: 0.75 }, color: Theme.STROKE })
          .onClick(() => {})
        }
        .width('100%').height('100%').backgroundColor('#8C000000')
        .onClick(() => { this.closeCatalogue(); })
      }

      if (this.showShelf) {
        RadarShelf({
          hostActive: this.shelfHostActive,
          backSignal: this.shelfBackTick,
          onClose: (): void => { this.closeShelf(); }
        })
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
