import { router } from '@kit.ArkUI';
import { httpGet, httpPost, HttpError } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';

interface ArrivalRow {
  id: number;
  title: string;
  number: string;
  reason: string;
  status: string;
  at: string;
  read: boolean;
  item_id: number;
  source_id: number;
  canonical_key: string;
  can_want: boolean;
}
interface ArrivalIncomplete { target: string; reason: string; }
interface ArrivalsPayload { unread: number; drama_unread: number; today: number; next_before: number; items: ArrivalRow[]; incomplete: ArrivalIncomplete[]; }
interface SeenBody { ids: number[]; }
interface ArrivalDetailRouteParams { id: number; focusSourceId: number; }

const RAW_URI_RE: RegExp = /(?:https?|ftp|file):\/\/\S+|(?:magnet:|ed2k:|thunder:|urn:btih:|xt=urn:btih:)\S*/gi;
const CRED_RE: RegExp = /[a-z0-9._%+-]+:[^@\s]+@/gi;
const WIN_PATH_RE: RegExp = /(?:[A-Za-z]:\\|\\\\[^\s\\]+\\)[^\s,，。;；)）]+/g;
const UNIX_PATH_RE: RegExp = /(^|[\s(（:：])\/(?:mnt|volume\d*|home|Users|root|var|etc|tmp|opt|srv|data|media|nas|share|storage)\/[^\s,，。;；)）]+/gi;

function sanitizeText(raw: Object | undefined | null): string {
  if (typeof raw !== 'string') { return ''; }
  return (raw as string).replace(RAW_URI_RE, '').replace(CRED_RE, '').replace(WIN_PATH_RE, '').replace(UNIX_PATH_RE, '$1').replace(/\s+/g, ' ').trim();
}
function safeInt(raw: Object | undefined | null): number {
  if (typeof raw === 'number' && isFinite(raw)) { return raw > 0 ? Math.trunc(raw) : 0; }
  if (typeof raw === 'string') { const n: number = Number(raw); return isFinite(n) && n > 0 ? Math.trunc(n) : 0; }
  return 0;
}
function pad2(n: number): string { return n < 10 ? `0${n}` : `${n}`; }
function formatArrivalTime(iso: string): string {
  if (iso.length === 0) { return ''; }
  const d: Date = new Date(iso);
  if (isNaN(d.getTime())) { return ''; }
  const now: Date = new Date();
  const diffMin: number = Math.floor((now.getTime() - d.getTime()) / 60000);
  if (diffMin >= -2 && diffMin < 1) { return '刚刚'; }
  if (diffMin >= 1 && diffMin < 60) { return `${diffMin} 分钟前`; }
  if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) {
    return `今天 ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }
  if (d.getFullYear() === now.getFullYear()) {
    return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}
function parseArrivals(rawText: string): ArrivalsPayload {
  const obj: Record<string, Object> = JSON.parse(rawText) as Record<string, Object>;
  const items: ArrivalRow[] = [];
  const incomplete: ArrivalIncomplete[] = [];
  if (obj === undefined || obj === null) { return { unread: 0, drama_unread: 0, today: 0, next_before: 0, items: items, incomplete: incomplete }; }
  if (Array.isArray(obj['items'])) {
    const src: Object[] = obj['items'] as Object[];
    for (let i: number = 0; i < src.length; i++) {
      const r: Record<string, Object> = src[i] as Record<string, Object>;
      if (r === undefined || r === null) { continue; }
      const id: number = safeInt(r['id']);
      if (id <= 0) { continue; }
      items.push({
        id: id, title: sanitizeText(r['title']), number: sanitizeText(r['number']),
        reason: sanitizeText(r['reason']), status: sanitizeText(r['status']),
        at: typeof r['at'] === 'string' ? (r['at'] as string).trim() : '',
        read: Boolean(r['read']), item_id: safeInt(r['item_id']), source_id: safeInt(r['source_id']),
        canonical_key: typeof r['canonical_key'] === 'string' ? (r['canonical_key'] as string).trim() : '',
        can_want: Boolean(r['can_want'])
      });
    }
  }
  if (Array.isArray(obj['incomplete'])) {
    const rawInc: Object[] = obj['incomplete'] as Object[];
    for (let i: number = 0; i < rawInc.length; i++) {
      const inc: Record<string, Object> = rawInc[i] as Record<string, Object>;
      if (inc === undefined || inc === null) { continue; }
      const target: string = sanitizeText(inc['target']);
      const reason: string = sanitizeText(inc['reason']);
      if (target.length === 0 && reason.length === 0) { continue; }
      incomplete.push({ target: target.length > 0 ? target : '未命名订阅', reason: reason.length > 0 ? reason : '尚未完成检查' });
    }
  }
  return { unread: safeInt(obj['unread']), drama_unread: safeInt(obj['drama_unread']), today: safeInt(obj['today']), next_before: safeInt(obj['next_before']), items: items, incomplete: incomplete };
}
function safeError(err: Object, fallback: string): string {
  if (err instanceof HttpError) {
    if (err.code === 401) { return '登录状态已失效，请重新登录后再试。'; }
    if (err.code === 403) { return '当前账号无权查看或操作该动态，请联系管理员确认权限。'; }
    if (err.code === 404 || err.code === 405 || err.code === 501) { return '当前服务端版本暂不支持「离开期间」动态，请升级服务端后再试。'; }
    if (err.code === 408 || err.code === 504) { return '请求超时，请检查网络后重试。'; }
    if (err.code === 429) { return '操作过于频繁，请稍后再试。'; }
    if (err.code >= 500) { return '服务端暂时繁忙，请稍后重试。'; }
  }
  return fallback;
}

@Entry
@Component
struct ArrivalsPage {
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaUserName') @Watch('onAccountChange') userName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountChange') userRole: string = '';
  @StorageProp('averaIsAdmin') @Watch('onAccountChange') storageAdmin: boolean = false;
  @State period: string = 'unread';
  @State loggedOut: boolean = false;
  @State cursorStack: number[] = [0];
  @State items: ArrivalRow[] = [];
  @State incomplete: ArrivalIncomplete[] = [];
  @State allPending: boolean = false;
  @State dramaCount: number = 0;
  @State unreadCount: number = 0;
  private refreshDrama: boolean = false;
  @State todayCount: number = 0;
  @State nextBefore: number = 0;
  @State countsReady: boolean = false;
  @State loaded: boolean = false;
  @State loading: boolean = false;
  @State error: string = '';
  @State markingSeen: boolean = false;
  @State wantingId: number = 0;
  @State feedbackText: string = '';
  @State feedbackIsError: boolean = false;
  @State renderTick: number = 0;

  private alive: boolean = true;
  private epoch: number = 0;
  private tabEpoch: number = 0;
  private reqSeq: number = 0;
  private seenInFlight: boolean = false;
  private wantInFlight: boolean = false;
  private boundSession: AccountSession = Store.I.captureSession();
  private scroller: Scroller = new Scroller();

  aboutToAppear(): void { this.alive = true; this.resetForSession(); }
  onPageShow(): void {
    if (!Store.I.isSessionCurrent(this.boundSession) || !this.hasSession()) {
      this.resetForSession();
    } else if (this.refreshDrama) {
      this.refreshDrama = false;
      this.handleRefresh();
    }
  }
  aboutToDisappear(): void { this.alive = false; this.epoch++; }
  private hasSession(): boolean { return Store.I.ready && Store.I.user.length > 0 && Store.I.token.trim().length > 0; }
  private onAccountChange(): void { if (this.alive && (!Store.I.isSessionCurrent(this.boundSession) || !this.hasSession())) { this.resetForSession(); } }
  private reqAlive(e: number, s: AccountSession): boolean { return this.alive && e === this.epoch && Store.I.isSessionCurrent(s) && this.hasSession(); }
  private actionBusy(): boolean { return this.markingSeen || this.wantingId > 0 || this.seenInFlight || this.wantInFlight; }
  private currentBefore(): number { return this.cursorStack.length > 0 ? this.cursorStack[this.cursorStack.length - 1] : 0; }
  private validNextBefore(): number { const cur: number = this.currentBefore(); return this.nextBefore > 0 && this.nextBefore !== cur ? this.nextBefore : 0; }
  private hasPrev(): boolean { return this.cursorStack.length > 1; }
  private hasNext(): boolean { return this.validNextBefore() > 0; }
  private scrollTop(): void { try { this.scroller.scrollToIndex(0); } catch (_e) {} }

  private pageUnreadIds(): number[] {
    const out: number[] = [];
    for (let i: number = 0; i < this.items.length; i++) {
      const row: ArrivalRow = this.items[i];
      if (!row.read && row.id > 0 && out.indexOf(row.id) < 0) { out.push(row.id); }
    }
    return out;
  }
  private pageUnreadCount(): number { return this.pageUnreadIds().length; }

  private resetForSession(): void {
    this.allPending = false;
    this.epoch++; this.tabEpoch++; this.reqSeq++;
    this.seenInFlight = false; this.wantInFlight = false;
    this.boundSession = Store.I.captureSession();
    this.period = 'unread'; this.cursorStack = [0];
    this.dramaCount = 0; this.refreshDrama = false;
    this.items = []; this.incomplete = []; this.unreadCount = 0; this.todayCount = 0; this.nextBefore = 0;
    this.countsReady = false; this.loaded = false; this.loading = false; this.error = '';
    this.markingSeen = false; this.wantingId = 0; this.feedbackText = ''; this.feedbackIsError = false;
    if (!this.hasSession()) { this.loggedOut = true; return; }
    this.loggedOut = false;
    this.loadPage('unread', 0, true);
  }
  private switchPeriod(next: string): void {
    if (this.period === next || this.actionBusy()) { return; }
    this.period = next; this.tabEpoch++; this.reqSeq++;
    this.cursorStack = [0]; this.nextBefore = 0; this.items = []; this.incomplete = [];
    this.loaded = false; this.loading = false; this.error = ''; this.feedbackText = ''; this.feedbackIsError = false;
    this.scrollTop();
    this.loadPage(next, 0, true);
  }
  private handleRefresh(): void {
    if (!this.hasSession() || this.loading || this.actionBusy()) { return; }
    const onFirst: boolean = this.cursorStack.length === 1 && this.currentBefore() === 0;
    this.cursorStack = [0]; this.feedbackText = ''; this.feedbackIsError = false;
    this.scrollTop();
    this.loadPage(this.period, 0, !onFirst);
  }
  private goPrevPage(): void {
    if (!this.hasPrev() || this.loading || this.actionBusy()) { return; }
    const nextStack: number[] = this.cursorStack.slice(0, this.cursorStack.length - 1);
    this.cursorStack = nextStack.length > 0 ? nextStack : [0];
    this.feedbackText = ''; this.feedbackIsError = false;
    this.scrollTop();
    this.loadPage(this.period, this.currentBefore(), true);
  }
  private goNextPage(): void {
    const nb: number = this.validNextBefore();
    if (nb <= 0 || this.loading || this.actionBusy()) { return; }
    this.cursorStack = this.cursorStack.concat([nb]);
    this.feedbackText = ''; this.feedbackIsError = false;
    this.scrollTop();
    this.loadPage(this.period, nb, true);
  }

  private async loadPage(targetPeriod: string, before: number, clearList: boolean): Promise<void> {
    if (!this.hasSession()) { return; }
    const e: number = this.epoch; const t: number = this.tabEpoch;
    const s: AccountSession = this.boundSession; const seq: number = ++this.reqSeq;
    if (clearList) { this.items = []; this.nextBefore = 0; this.loaded = false; }
    this.loading = true; this.error = '';
    const offsetMin: number = Math.trunc(-new Date().getTimezoneOffset());
    const safeBefore: number = before > 0 ? Math.trunc(before) : 0;
    const url: string = `${Store.I.user}/api/v1/discovery/updates?period=${encodeURIComponent(targetPeriod)}` +
      `&offset_min=${encodeURIComponent(`${offsetMin}`)}&before=${encodeURIComponent(`${safeBefore}`)}`;
    try {
      const raw: string = await httpGet(url, Store.I.token);
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== this.reqSeq) { return; }
      const data: ArrivalsPayload = parseArrivals(raw);
      this.dramaCount = data.drama_unread;
      this.unreadCount = data.unread + data.drama_unread; this.todayCount = data.today; this.nextBefore = data.next_before;
      this.items = data.items; this.incomplete = data.incomplete;
      this.countsReady = true; this.loaded = true; this.error = ''; this.renderTick++;
    } catch (err) {
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== this.reqSeq) { return; }
      this.error = safeError(err as Object, '动态暂时读取失败，请检查与服务器的连接后重试。');
    } finally {
      if (this.reqAlive(e, s) && t === this.tabEpoch && seq === this.reqSeq) { this.loading = false; }
    }
  }

  private async markPageSeen(): Promise<void> {
    const ids: number[] = this.pageUnreadIds();
    if (!this.hasSession() || ids.length === 0 || this.loading || this.error.length > 0 || this.actionBusy()) { return; }
    const e: number = this.epoch; const t: number = this.tabEpoch;
    const s: AccountSession = this.boundSession; const reqPeriod: string = this.period;
    this.seenInFlight = true; this.markingSeen = true; this.feedbackText = ''; this.feedbackIsError = false;
    try {
      const body: SeenBody = { ids: ids };
      const raw: string = await httpPost(`${Store.I.user}/api/v1/discovery/updates/seen`, Store.I.token, JSON.stringify(body));
      if (!this.reqAlive(e, s) || t !== this.tabEpoch) { return; }
      const obj: Record<string, Object> | undefined = raw.trim().length > 0 ? JSON.parse(raw) as Record<string, Object> : undefined;
      const confirmed: number = obj !== undefined && obj !== null ? safeInt(obj['confirmed']) : 0;
      this.feedbackIsError = false;
      this.feedbackText = confirmed === ids.length ? `已确认本页 ${confirmed} 条已读` : `已确认 ${confirmed} 条已读，动态已刷新`;
      this.seenInFlight = false; this.markingSeen = false;
      if (reqPeriod === 'unread') {
        this.cursorStack = [0]; this.scrollTop(); this.loadPage('unread', 0, false);
      } else {
        this.loadPage(reqPeriod, this.currentBefore(), false);
      }
    } catch (err) {
      if (this.reqAlive(e, s) && t === this.tabEpoch) {
        this.feedbackIsError = true; this.feedbackText = safeError(err as Object, '标记已读失败，请稍后重试。');
      }
    } finally {
      if (this.reqAlive(e, s) && t === this.tabEpoch) { this.seenInFlight = false; this.markingSeen = false; }
    }
  }

  private async wantItem(row: ArrivalRow): Promise<void> {
    if (!this.hasSession() || !row.can_want || row.id <= 0 || this.loading || this.actionBusy()) { return; }
    const e: number = this.epoch; const t: number = this.tabEpoch; const s: AccountSession = this.boundSession;
    this.wantInFlight = true; this.wantingId = row.id; this.feedbackText = ''; this.feedbackIsError = false;
    try {
      await httpPost(`${Store.I.user}/api/v1/discovery/updates/${encodeURIComponent(`${row.id}`)}/want`, Store.I.token, '{}');
      if (!this.reqAlive(e, s) || t !== this.tabEpoch) { return; }
      const label: string = row.number.length > 0 ? row.number : (row.title.length > 0 ? row.title : '该作品');
      this.feedbackIsError = false; this.feedbackText = `「${label}」已加入想看`;
      this.wantInFlight = false; this.wantingId = 0;
      this.loadPage(this.period, this.currentBefore(), false);
    } catch (err) {
      if (this.reqAlive(e, s) && t === this.tabEpoch) {
        this.feedbackIsError = true; this.feedbackText = safeError(err as Object, '加入想看失败，请稍后重试。');
      }
    } finally {
      if (this.reqAlive(e, s) && t === this.tabEpoch) { this.wantInFlight = false; this.wantingId = 0; }
    }
  }

  private openDetail(row: ArrivalRow): void {
    if (row.item_id <= 0 || this.actionBusy()) { return; }
    const params: ArrivalDetailRouteParams = { id: row.item_id, focusSourceId: row.source_id > 0 ? row.source_id : 0 };
    router.pushUrl({ url: 'pages/DetailPage', params: params });
  }
  private subtitleText(): string { return this.period === 'unread' ? '打开动态不会自动标为已读' : '今天收到的动态，包括已读'; }

  @Builder
  TabPill(label: string, key: string) {
    Row({ space: 6 }) {
      Text(label).fontSize(13).fontWeight(this.period === key ? FontWeight.Bold : FontWeight.Medium)
        .fontColor(this.period === key ? Theme.ACCENT_INK : Theme.TEXT_DIM)
      if (this.countsReady) {
        Text(`${key === 'unread' ? this.unreadCount : this.todayCount}`).fontSize(11).fontColor(this.period === key ? Theme.ACCENT_INK : Theme.TEXT_FAINT)
          .padding({ left: 6, right: 6, top: 1, bottom: 1 }).backgroundColor(Theme.alphaOf(Theme.BG, 0.45)).borderRadius(Theme.R_PILL)
      }
    }.padding({ left: 14, right: 14, top: 7, bottom: 7 })
      .backgroundColor(this.period === key ? Theme.accentAlpha(0.22) : Theme.CARD)
      .border({ width: 0.75, color: this.period === key ? Theme.inkAlpha(0.48) : Theme.STROKE })
      .borderRadius(Theme.R_PILL).opacity(this.actionBusy() ? 0.6 : 1).onClick(() => { this.switchPeriod(key); })
  }

  @Builder
  StateBox(msg: string, sub: string, isErr: boolean, btnText: string, onBtn: () => void) {
    Column({ space: 8 }) {
      Text(msg).fontSize(14).fontWeight(FontWeight.Medium).fontColor(isErr ? Theme.DANGER : Theme.TEXT).textAlign(TextAlign.Center)
      if (sub.length > 0) { Text(sub).fontSize(12).fontColor(Theme.TEXT_DIM).textAlign(TextAlign.Center).lineHeight(18) }
      if (btnText.length > 0) {
        Text(btnText).fontSize(13).fontWeight(FontWeight.Medium).fontColor(Theme.ON_ACCENT)
          .padding({ left: 18, right: 18, top: 8, bottom: 8 }).borderRadius(Theme.R_PILL)
          .linearGradient(Theme.ctaGradient()).onClick(() => { onBtn(); })
      }
    }.width('100%').padding({ left: 24, right: 24, top: 44, bottom: 44 }).justifyContent(FlexAlign.Center).alignItems(HorizontalAlign.Center)
  }

  @Builder
  IncompleteSection() {
    Column({ space: 8 }) {
      Text(`未查完（${this.incomplete.length} 项 · 不计入新片）`).fontSize(12).fontWeight(FontWeight.Bold).fontColor(Theme.GOLD)
      ForEach(this.allPending ? this.incomplete : this.incomplete.slice(0, 2), (inc: ArrivalIncomplete, idx: number) => {
        Column({ space: 2 }) {
          Text(inc.target).fontSize(12.5).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text(inc.reason).fontSize(11.5).fontColor(Theme.TEXT_DIM).lineHeight(16)
        }.width('100%').padding({ left: 10, right: 10, top: 7, bottom: 7 })
          .backgroundColor(Theme.alphaOf(Theme.BG, 0.48)).borderRadius(Theme.R_IMG).alignItems(HorizontalAlign.Start)
      }, (inc: ArrivalIncomplete, idx: number) => `inc-${idx}-${inc.target}-${this.renderTick}`)
      if (this.incomplete.length > 2) {
        Text(this.allPending ? '收起' : `查看其余 ${this.incomplete.length - 2} 项`)
          .fontSize(12).fontColor(Theme.GOLD).height(32)
          .onClick(() => { this.allPending = !this.allPending; })
      }
    }.width('100%').padding(12).backgroundColor(Theme.alphaOf(Theme.GOLD, 0.10))
      .border({ width: 0.75, color: Theme.alphaOf(Theme.GOLD, 0.34) }).borderRadius(Theme.R_CARD).alignItems(HorizontalAlign.Start)
  }

  @Builder
  ArrivalCard(row: ArrivalRow) {
    Column({ space: 8 }) {
      Row({ space: 6 }) {
        if (!row.read) { Column().width(7).height(7).borderRadius(4).backgroundColor(Theme.ACCENT) }
        if (row.status.length > 0) {
          Text(row.status).fontSize(11).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT).maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis }).constraintSize({ maxWidth: '62%' })
            .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 }).backgroundColor(Theme.CARD_HI)
            .border({ width: 0.5, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
        }
        if (row.read) {
          Text('已读').fontSize(10.5).fontColor(Theme.TEXT_FAINT).padding({ left: 7, right: 7, top: 2, bottom: 2 })
            .backgroundColor(Theme.alphaOf(Theme.BG, 0.45)).borderRadius(Theme.R_PILL)
        }
        Blank()
        if (formatArrivalTime(row.at).length > 0) { Text(formatArrivalTime(row.at)).fontSize(11).fontColor(Theme.TEXT_FAINT) }
      }.width('100%').alignItems(VerticalAlign.Center)

      Column({ space: 4 }) {
        if (row.number.length > 0 && row.number !== (row.title.length > 0 ? row.title : row.number)) {
          Text(row.number).fontSize(11.5).fontWeight(FontWeight.Bold).fontColor(Theme.ACCENT_INK).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        }
        Text(row.title.length > 0 ? row.title : (row.number.length > 0 ? row.number : '未命名条目'))
          .fontSize(14).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).lineHeight(20)
        if (row.reason.length > 0) { Text(row.reason).fontSize(12).fontColor(Theme.TEXT_DIM).lineHeight(17) }
      }.width('100%').alignItems(HorizontalAlign.Start)

      if (row.item_id > 0 || row.can_want) {
        Row({ space: 8 }) {
          if (row.item_id > 0) {
            Text(row.source_id > 0 ? '查看版本' : '查看详情').fontSize(12).fontWeight(FontWeight.Medium).fontColor(Theme.ON_ACCENT)
              .padding({ left: 12, right: 12, top: 6, bottom: 6 }).borderRadius(Theme.R_PILL)
              .linearGradient(Theme.ctaGradient()).opacity(this.actionBusy() ? 0.55 : 1).onClick(() => { this.openDetail(row); })
          }
          if (row.can_want) {
            Text(this.wantingId === row.id ? '提交中…' : '想看').fontSize(12).fontWeight(FontWeight.Medium)
              .fontColor(row.item_id > 0 ? Theme.ACCENT_INK : Theme.ON_ACCENT).padding({ left: 12, right: 12, top: 6, bottom: 6 })
              .backgroundColor(row.item_id > 0 ? Theme.accentAlpha(0.18) : Theme.ACCENT)
              .border({ width: 0.75, color: row.item_id > 0 ? Theme.inkAlpha(0.45) : Theme.STROKE_HI }).borderRadius(Theme.R_PILL)
              .opacity(this.actionBusy() || this.loading ? 0.55 : 1).onClick(() => { this.wantItem(row); })
          }
        }.width('100%').alignItems(VerticalAlign.Center)
      }
    }.width('100%').padding(13).backgroundColor(row.read ? Theme.alphaOf(Theme.CARD, 0.72) : Theme.CARD)
      .border({ width: 0.75, color: row.read ? Theme.STROKE : Theme.STROKE_HI }).borderRadius(Theme.R_CARD).alignItems(HorizontalAlign.Start)
  }

  build() {
    Column() {
      Row({ space: 10 }) {
        Row() { Text('‹').fontSize(22).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT) }
          .width(36).height(36).borderRadius(18).justifyContent(FlexAlign.Center)
          .backgroundColor(Theme.CARD).border({ width: 0.75, color: Theme.STROKE }).onClick(() => { router.back(); })
        Column({ space: 2 }) {
          Text('离开期间').fontSize(Theme.T_TITLE).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT)
          Text(this.subtitleText()).fontSize(Theme.T_META).fontColor(Theme.TEXT_FAINT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        }.alignItems(HorizontalAlign.Start).layoutWeight(1)
      }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: this.topInset + 8, bottom: 8 })

      Row({ space: 8 }) {
        this.TabPill('离开期间', 'unread')
        this.TabPill('今天', 'today')
        Blank()
        Text(this.loading ? '刷新中…' : '刷新').fontSize(12).fontColor(Theme.TEXT_DIM)
          .padding({ left: 10, right: 10, top: 6, bottom: 6 }).backgroundColor(Theme.CARD)
          .border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
          .opacity(this.loading || this.actionBusy() ? 0.5 : 1).onClick(() => { this.handleRefresh(); })
      }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 10 }).alignItems(VerticalAlign.Center)

      if (this.feedbackText.length > 0) {
        Row({ space: 8 }) {
          Text(this.feedbackText).fontSize(12).fontColor(this.feedbackIsError ? Theme.DANGER : Theme.ACCENT_INK).layoutWeight(1)
          Text('✕').fontSize(12).fontColor(Theme.TEXT_FAINT).onClick(() => { this.feedbackText = ''; })
        }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
      }
      if (this.error.length > 0 && (this.loaded || this.items.length > 0)) {
        Column() {
          Row({ space: 8 }) {
            Text(this.error).fontSize(12).fontColor(Theme.DANGER).layoutWeight(1)
            Text('重试').fontSize(11.5).fontColor(Theme.TEXT).padding({ left: 10, right: 10, top: 4, bottom: 4 })
              .backgroundColor(Theme.CARD_HI).border({ width: 0.6, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
              .onClick(() => { this.loadPage(this.period, this.currentBefore(), false); })
          }.width('100%').padding({ left: 12, right: 12, top: 8, bottom: 8 }).backgroundColor(Theme.alphaOf(Theme.DANGER, 0.12))
            .border({ width: 0.6, color: Theme.alphaOf(Theme.DANGER, 0.35) }).borderRadius(Theme.R_IMG)
        }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
      }

      if (this.loggedOut) {
        Column() { this.StateBox('请先登录账号', '登录有效账号后可查看离开期间与今天的个人动态。', false, '', () => {}) }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      } else if (this.loading && !this.loaded && this.items.length === 0) {
        Column() { this.StateBox('正在加载动态…', '', false, '', () => {}) }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      } else if (this.error.length > 0 && !this.loaded && this.items.length === 0) {
        Column() { this.StateBox(this.error, '', true, '重新加载', () => { this.loadPage(this.period, this.currentBefore(), true); }) }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      } else {
        List({ space: 10, scroller: this.scroller }) {
          if (this.incomplete.length > 0) { ListItem() { this.IncompleteSection() } }
          if (this.period === 'unread' && !this.hasPrev() && this.dramaCount > 0) {
            ListItem() {
              Row({ space: 8 }) {
                Text(`${this.dramaCount} 部短剧有新集`).fontSize(14).fontColor(Theme.TEXT).layoutWeight(1)
                Text('查看追更 ›').fontSize(13).fontColor(Theme.ACCENT_INK)
              }.width('100%').padding(16).backgroundColor(Theme.ACCENT_SOFT).borderRadius(Theme.R_CARD)
              .onClick(() => {
                if (this.loading || this.actionBusy()) { return; }
                this.refreshDrama = true;
                router.pushUrl({ url: 'pages/ShortDramaPage', params: { following: true } });
              })
            }
          }
          if (this.items.length === 0 && !(this.period === 'unread' && !this.hasPrev() && this.dramaCount > 0)) {
            ListItem() {
              if (this.cursorStack.length > 1) {
                this.StateBox('当前页已无更多记录', '动态位置可能已更新，可回到第一页继续查看。', false, '回到第一页', () => { this.handleRefresh(); })
              } else if (this.period === 'unread') {
                this.StateBox('离开期间暂无未读动态', this.incomplete.length > 0 ? '还有部分来源没查完。' : (this.todayCount > 0 ? `今天共有 ${this.todayCount} 条动态，可切到「今天」回看。` : '有新动态时会按账号汇总在此。'),
                  false, this.todayCount > 0 ? `查看今天 (${this.todayCount})` : '', () => { this.switchPeriod('today'); })
              } else {
                this.StateBox('今天暂无动态', this.unreadCount > 0 ? `离开期间还有 ${this.unreadCount} 条未读动态。` : '有新动态时会显示在这里。',
                  false, this.unreadCount > 0 ? `查看离开期间 (${this.unreadCount})` : '', () => { this.switchPeriod('unread'); })
              }
            }
          } else {
            ForEach(this.items, (row: ArrivalRow) => { ListItem() { this.ArrivalCard(row) } }, (row: ArrivalRow) => `arr-${row.id}-${this.renderTick}`)
          }
        }.width('100%').layoutWeight(1).padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 12 + Theme.navInset() }).opacity(this.loading ? 0.72 : 1).scrollBar(BarState.Off)
      }

      if (!this.loggedOut && (this.pageUnreadCount() > 0 || this.hasNext() || this.hasPrev())) {
        Column() {
          Divider().color(Theme.STROKE).strokeWidth(0.6)
          Row({ space: 8 }) {
            Text(this.markingSeen ? '标记中…' : (this.pageUnreadCount() > 0 ? `这页已读 (${this.pageUnreadCount()})` : '这页已读'))
              .fontSize(12).fontWeight(FontWeight.Medium)
              .fontColor(this.pageUnreadCount() > 0 && this.error.length === 0 ? Theme.ACCENT_INK : Theme.TEXT_FAINT)
              .padding({ left: 12, right: 12, top: 7, bottom: 7 })
              .backgroundColor(this.pageUnreadCount() > 0 && this.error.length === 0 ? Theme.accentAlpha(0.20) : Theme.CARD)
              .border({ width: 0.75, color: this.pageUnreadCount() > 0 && this.error.length === 0 ? Theme.inkAlpha(0.45) : Theme.STROKE })
              .borderRadius(Theme.R_PILL).opacity(this.pageUnreadCount() === 0 || this.loading || this.error.length > 0 || this.actionBusy() ? 0.45 : 1)
              .onClick(() => { this.markPageSeen(); })
            Blank()
            if (this.hasPrev() || this.hasNext()) {
            Text('上一页').fontSize(12).fontColor(this.hasPrev() ? Theme.TEXT : Theme.TEXT_FAINT)
              .padding({ left: 10, right: 10, top: 6, bottom: 6 }).backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
              .opacity(!this.hasPrev() || this.loading || this.actionBusy() ? 0.4 : 1).onClick(() => { this.goPrevPage(); })
            Text(`第 ${this.cursorStack.length} 页`).fontSize(11.5).fontColor(Theme.TEXT_DIM)
            Text('下一页').fontSize(12).fontColor(this.hasNext() ? Theme.TEXT : Theme.TEXT_FAINT)
              .padding({ left: 10, right: 10, top: 6, bottom: 6 }).backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
              .opacity(!this.hasNext() || this.loading || this.actionBusy() ? 0.4 : 1).onClick(() => { this.goNextPage(); })
            }
          }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 10, bottom: 10 + Theme.navInset() }).alignItems(VerticalAlign.Center)
        }.width('100%').backgroundColor(Theme.BG_RAISED)
      }
    }.width('100%').height('100%').backgroundColor(Theme.BG).expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
