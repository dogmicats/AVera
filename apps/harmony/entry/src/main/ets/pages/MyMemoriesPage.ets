import { router } from '@kit.ArkUI';
import { httpGet, httpPost, HttpError } from '../common/Http';
import { AccountSession, Store, trimBase } from '../common/Store';
import { Theme } from '../common/Theme';

interface MemoryCollection { id: number; name: string; }
interface MemoryComment { id: number; body: string; at: string; }
interface MemoryMoment {
  kind: string;
  id: number;
  source_id: number;
  ms: number;
  end_ms: number;
  playlist_id: number;
  quick_save: boolean;
  record_key: string;
  body: string;
  at: string;
  label: string;
  status: string;
}
interface WorkMemory {
  item_id: number;
  canonical_key: string;
  number: string;
  title: string;
  poster: string;
  favorite: boolean;
  score: number;
  collections: MemoryCollection[];
  comments: MemoryComment[];
  moments: MemoryMoment[];
  moment_count: number;
  comment_count: number;
  updated_at: string;
  match: string;
}
interface MemoriesListResult { items: WorkMemory[]; total: number; next_offset: number; }
interface SearchMemoriesBody { q: string; offset: number; }
interface PlayMemoryBody { kind: string; id: number; source_id: number; ms: number; }
interface MemoryDetailRouteParams { id: number; }
interface MemoryPlayRouteParams { id: number; fileKey: string; autoplay: boolean; position: number; }

const PAGE_SIZE: number = 12;

function asStr(v: Object | undefined | null): string {
  return typeof v === 'string' ? (v as string).trim() : '';
}
function asInt(v: Object | undefined | null): number {
  if (typeof v === 'number' && isFinite(v)) { return Math.trunc(v); }
  if (typeof v === 'string') { const n: number = Number(v); return isFinite(n) ? Math.trunc(n) : 0; }
  return 0;
}
function asNum(v: Object | undefined | null): number {
  if (typeof v === 'number' && isFinite(v)) { return v; }
  if (typeof v === 'string') { const n: number = Number(v); return isFinite(n) ? n : 0; }
  return 0;
}
function pad2(n: number): string { return n < 10 ? `0${n}` : `${n}`; }
function formatMs(ms: number): string {
  const s0: number = isFinite(ms) && ms > 0 ? Math.floor(ms / 1000) : 0;
  const h: number = Math.floor(s0 / 3600);
  const m: number = Math.floor((s0 % 3600) / 60);
  const s: number = s0 % 60;
  return h > 0 ? `${h}:${pad2(m)}:${pad2(s)}` : `${pad2(m)}:${pad2(s)}`;
}
function formatDate(at: string): string {
  if (at.length === 0) { return ''; }
  const d: Date = new Date(at);
  if (isNaN(d.getTime())) { return ''; }
  return `${d.getFullYear()}.${pad2(d.getMonth() + 1)}.${pad2(d.getDate())}`;
}
function momentKey(m: MemoryMoment): string {
  return `${m.kind}:${m.record_key}:${m.source_id}:${m.ms}:${m.end_ms}:${m.id}`;
}
function momentKindText(kind: string): string {
  if (kind === 'pick') { return '截帧'; }
  if (kind === 'chapter') { return '章节'; }
  if (kind === 'segment') { return '片段'; }
  return '批注';
}
function momentTimeText(m: MemoryMoment): string {
  if ((m.kind === 'chapter' || m.kind === 'segment') && m.end_ms > m.ms) {
    return `${formatMs(m.ms)} - ${formatMs(m.end_ms)}`;
  }
  return formatMs(m.ms);
}
function normalizeStatus(raw: string): string {
  if (raw === 'matched' || raw === 'offline' || raw === 'changed' || raw === 'unknown') { return raw; }
  return 'unknown';
}
function statusBadgeText(status: string): string {
  if (status === 'matched') { return '回到这一幕'; }
  if (status === 'offline') { return '原文件离线'; }
  if (status === 'changed') { return '原版已变'; }
  return '版本不明';
}
function playReasonText(reason: string): string {
  if (reason === 'offline') { return '原文件当前离线，已保留当时的记录。'; }
  if (reason === 'changed') { return '片源版本已变动，不自动跳转，已保留记录。'; }
  if (reason === 'unknown') { return '无法确认原版本位置，已保留当时的记录。'; }
  if (reason === 'forbidden' || reason === 'unauthorized') { return '当前账号无权打开该片段。'; }
  return '找不到当时的片源或标记。请重新展开记录，或到作品详情查看其他版本。';
}
function safePosterUrl(raw: string): string {
  const s: string = raw.trim();
  const base: string = trimBase(Store.I.user);
  if (s.length === 0 || base.length === 0) { return ''; }
  if (!base.startsWith('http://') && !base.startsWith('https://')) { return ''; }
  if (s.indexOf('..') >= 0 || s.indexOf('\\') >= 0 || /[\r\n\s]/.test(s) || /[?&]token=/i.test(s)) { return ''; }
  if (s.startsWith('/api/')) { return `${base}${s}`; }
  if (s.startsWith(`${base}/api/`)) { return s; }
  return '';
}
function parseWork(raw: Object | undefined | null): WorkMemory | undefined {
  if (raw === undefined || raw === null || typeof raw !== 'object') { return undefined; }
  const r: Record<string, Object> = raw as Record<string, Object>;
  const itemId: number = asInt(r['item_id']);
  if (itemId <= 0) { return undefined; }
  const cols: MemoryCollection[] = [];
  if (Array.isArray(r['collections'])) {
    const src: Object[] = r['collections'] as Object[];
    for (let i: number = 0; i < src.length; i++) {
      const c: Record<string, Object> = src[i] as Record<string, Object>;
      if (c === undefined || c === null) { continue; }
      const name: string = asStr(c['name']);
      if (name.length > 0) { cols.push({ id: asInt(c['id']), name: name }); }
    }
  }
  const comments: MemoryComment[] = [];
  if (Array.isArray(r['comments'])) {
    const src: Object[] = r['comments'] as Object[];
    for (let i: number = 0; i < src.length; i++) {
      const c: Record<string, Object> = src[i] as Record<string, Object>;
      if (c === undefined || c === null) { continue; }
      const body: string = asStr(c['body']);
      if (body.length > 0) { comments.push({ id: asInt(c['id']), body: body, at: asStr(c['at']) }); }
    }
  }
  const moments: MemoryMoment[] = [];
  if (Array.isArray(r['moments'])) {
    const src: Object[] = r['moments'] as Object[];
    for (let i: number = 0; i < src.length; i++) {
      const m: Record<string, Object> = src[i] as Record<string, Object>;
      if (m === undefined || m === null) { continue; }
      const rawKind: string = asStr(m['kind']);
      // Picks use (source_id, ms) and record id zero. Annotations, chapters, and segments have positive id.
      const isRangeKind: boolean = rawKind === 'chapter' || rawKind === 'segment';
      const validKind: boolean = (rawKind === 'pick' && m['id'] === 0) ||
        ((rawKind === 'annotation' || isRangeKind) && Number.isSafeInteger(m['id']) && asInt(m['id']) > 0);
      const validTarget: boolean = Number.isSafeInteger(m['ms']) && asInt(m['ms']) >= 0 &&
        Number.isSafeInteger(m['source_id']) && asInt(m['source_id']) > 0;
      const safeMs: number = Math.max(0, asInt(m['ms']));
      const rawEndMs: number = Number.isSafeInteger(m['end_ms']) ? asInt(m['end_ms']) : 0;
      const safeEndMs: number = isRangeKind && rawEndMs > safeMs ? rawEndMs : 0;
      const rawPlaylistId: number = Number.isSafeInteger(m['playlist_id']) ? asInt(m['playlist_id']) : 0;
      moments.push({
        kind: validKind ? rawKind : 'annotation',
        id: asInt(m['id']),
        source_id: asInt(m['source_id']),
        ms: safeMs,
        end_ms: safeEndMs,
        playlist_id: rawPlaylistId > 0 ? rawPlaylistId : 0,
        quick_save: m['quick_save'] === true,
        record_key: asStr(m['record_key']),
        body: asStr(m['body']),
        at: asStr(m['at']),
        label: asStr(m['label']),
        status: validKind && (m['status'] !== 'matched' || validTarget) ? normalizeStatus(asStr(m['status'])) : 'unknown'
      });
    }
  }
  const scoreRaw: number = asNum(r['score']);
  return {
    item_id: itemId,
    canonical_key: asStr(r['canonical_key']),
    number: asStr(r['number']),
    title: asStr(r['title']),
    poster: asStr(r['poster']),
    favorite: Boolean(r['favorite']),
    score: scoreRaw > 0 ? scoreRaw : 0,
    collections: cols,
    comments: comments,
    moments: moments,
    moment_count: Math.max(moments.length, asInt(r['moment_count'])),
    comment_count: Math.max(comments.length, asInt(r['comment_count'])),
    updated_at: asStr(r['updated_at']),
    match: asStr(r['match'])
  };
}
function parseList(rawText: string, curOffset: number): MemoriesListResult {
  const obj: Record<string, Object> = JSON.parse(rawText) as Record<string, Object>;
  const items: WorkMemory[] = [];
  if (obj === undefined || obj === null) { return { items: items, total: 0, next_offset: -1 }; }
  if (Array.isArray(obj['items'])) {
    const src: Object[] = obj['items'] as Object[];
    for (let i: number = 0; i < src.length; i++) {
      const w: WorkMemory | undefined = parseWork(src[i]);
      if (w !== undefined) { items.push(w); }
    }
  }
  let nextOff: number = -1;
  const rawNext: Object | undefined = obj['next_offset'];
  if (typeof rawNext === 'number') {
    const n: number = rawNext as number;
    if (isFinite(n) && Math.trunc(n) > 0 && Math.trunc(n) !== curOffset) { nextOff = Math.trunc(n); }
  }
  return { items: items, total: Math.max(items.length, asInt(obj['total'])), next_offset: nextOff };
}
function mapError(err: Object, fallback: string, isDetail: boolean = false): string {
  if (err instanceof HttpError) {
    if (err.code === 401) { return '登录状态已失效，请重新登录后再试。'; }
    if (err.code === 403) { return '当前账号无权查看个人观影记录。'; }
    if (err.code === 404 || err.code === 405 || err.code === 501) {
      return isDetail ? '未找到该作品的观影记录。' : '当前服务端版本暂不支持观影记录，请升级后再试。';
    }
    if (err.code === 408 || err.code === 504) { return '请求超时，请检查网络后重试。'; }
    if (err.code === 429) { return '操作过于频繁，请稍后再试。'; }
    if (err.code >= 500) { return '服务端暂时繁忙，请稍后重试。'; }
  }
  return fallback;
}

@Entry
@Component
struct MyMemoriesPage {
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaUserName') @Watch('onAccountChange') userName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountChange') userRole: string = '';
  @StorageProp('averaIsAdmin') @Watch('onAccountChange') storageAdmin: boolean = false;

  @State loggedOut: boolean = false;
  @State inputText: string = '';
  @State activeQuery: string = '';
  @State pageOffset: number = 0;
  @State offsetHistory: number[] = [];
  @State nextOffset: number = -1;
  @State total: number = 0;
  @State items: WorkMemory[] = [];
  @State loaded: boolean = false;
  @State loading: boolean = false;
  @State error: string = '';
  @State expandedItemId: number = 0;
  @State expandedReady: boolean = false;
  @State expandedCols: MemoryCollection[] = [];
  @State expandedComments: MemoryComment[] = [];
  @State expandedMoments: MemoryMoment[] = [];
  @State detailLoading: boolean = false;
  @State detailError: string = '';
  @State playingKey: string = '';
  @State playNotice: string = '';
  @State failedPosterIds: number[] = [];
  @State renderTick: number = 0;

  private alive: boolean = false;
  private visible: boolean = false;
  private epoch: number = 0;
  private listSeq: number = 0;
  private detailSeq: number = 0;
  private playSeq: number = 0;
  private boundSession: AccountSession = Store.I.captureSession();
  private scroller: Scroller = new Scroller();

  aboutToAppear(): void { this.alive = true; this.visible = true; this.resetForSession(); }
  onPageShow(): void {
    this.visible = true;
    if (!Store.I.isSessionCurrent(this.boundSession) || !this.hasSession()) {
      this.resetForSession();
    } else if (!this.loaded && !this.loading && this.error.length === 0) {
      this.loadList(this.activeQuery, this.pageOffset);
    }
  }
  onPageHide(): void {
    this.visible = false;
    this.listSeq++; this.detailSeq++; this.playSeq++;
    this.loading = false; this.playingKey = '';
    if (this.detailLoading) {
      this.detailLoading = false; this.expandedItemId = 0; this.expandedReady = false;
      this.expandedCols = []; this.expandedComments = []; this.expandedMoments = [];
    }
    this.renderTick++;
  }
  aboutToDisappear(): void {
    this.alive = false; this.visible = false;
    this.epoch++; this.listSeq++; this.detailSeq++; this.playSeq++;
  }
  private hasSession(): boolean { return Store.I.ready && Store.I.user.length > 0 && Store.I.token.trim().length > 0; }
  private onAccountChange(): void {
    if (this.alive && (!Store.I.isSessionCurrent(this.boundSession) || !this.hasSession())) { this.resetForSession(); }
  }
  private reqAlive(e: number, s: AccountSession): boolean {
    return this.alive && this.visible && e === this.epoch && Store.I.isSessionCurrent(s) && this.hasSession();
  }
  private scrollTop(): void { try { this.scroller.scrollToIndex(0); } catch (_e) {} }

  private clearExpand(): void {
    this.detailSeq++; this.playSeq++;
    this.expandedItemId = 0; this.expandedReady = false;
    this.expandedCols = []; this.expandedComments = []; this.expandedMoments = [];
    this.detailLoading = false; this.detailError = '';
    this.playingKey = ''; this.playNotice = '';
    this.renderTick++;
  }
  private resetForSession(): void {
    this.epoch++; this.listSeq++; this.detailSeq++; this.playSeq++;
    this.boundSession = Store.I.captureSession();
    this.inputText = ''; this.activeQuery = '';
    this.pageOffset = 0; this.offsetHistory = []; this.nextOffset = -1; this.total = 0;
    this.items = []; this.loaded = false; this.loading = false; this.error = '';
    this.expandedItemId = 0; this.expandedReady = false;
    this.expandedCols = []; this.expandedComments = []; this.expandedMoments = [];
    this.detailLoading = false; this.detailError = '';
    this.playingKey = ''; this.playNotice = ''; this.failedPosterIds = []; this.renderTick++;
    if (!this.hasSession()) { this.loggedOut = true; return; }
    this.loggedOut = false;
    this.loadList('', 0);
  }
  private submitSearch(): void {
    this.getUIContext().getFocusController().clearFocus();
    if (!this.hasSession()) { return; }
    const q: string = this.inputText.trim();
    this.clearExpand();
    this.activeQuery = q; this.pageOffset = 0; this.offsetHistory = []; this.nextOffset = -1;
    this.scrollTop();
    this.loadList(q, 0);
  }
  private clearSearch(): void {
    this.getUIContext().getFocusController().clearFocus();
    this.inputText = '';
    if (this.activeQuery.length > 0 || this.pageOffset > 0) {
      this.clearExpand();
      this.activeQuery = ''; this.pageOffset = 0; this.offsetHistory = []; this.nextOffset = -1;
      this.scrollTop();
      this.loadList('', 0);
    }
  }
  private goPrev(): void {
    if (this.loading || this.pageOffset <= 0) { return; }
    const prev: number = this.offsetHistory.length > 0
      ? this.offsetHistory[this.offsetHistory.length - 1]
      : Math.max(0, this.pageOffset - PAGE_SIZE);
    this.offsetHistory = this.offsetHistory.length > 0
      ? this.offsetHistory.slice(0, this.offsetHistory.length - 1) : [];
    this.pageOffset = prev;
    this.clearExpand(); this.scrollTop();
    this.loadList(this.activeQuery, prev);
  }
  private goNext(): void {
    if (this.loading || this.nextOffset < 0) { return; }
    const next: number = this.nextOffset;
    this.offsetHistory = this.offsetHistory.concat([this.pageOffset]);
    this.pageOffset = next;
    this.clearExpand(); this.scrollTop();
    this.loadList(this.activeQuery, next);
  }
  private async loadList(q: string, targetOffset: number): Promise<void> {
    if (!this.hasSession()) { return; }
    const e: number = this.epoch; const s: AccountSession = this.boundSession; const seq: number = ++this.listSeq;
    const safeOff: number = targetOffset > 0 ? Math.trunc(targetOffset) : 0;
    this.loading = true; this.error = '';
    this.items = []; this.loaded = false; this.nextOffset = -1;
    try {
      let raw: string = '';
      if (q.length === 0) {
        raw = await httpGet(`${Store.I.user}/api/v1/memories?offset=${safeOff}`, Store.I.token);
      } else {
        const body: SearchMemoriesBody = { q: q, offset: safeOff };
        raw = await httpPost(`${Store.I.user}/api/v1/memories/search`, Store.I.token, JSON.stringify(body));
      }
      if (!this.reqAlive(e, s) || seq !== this.listSeq) { return; }
      const data: MemoriesListResult = parseList(raw, safeOff);
      this.items = data.items; this.total = data.total; this.nextOffset = data.next_offset;
      this.loaded = true; this.error = ''; this.renderTick++;
    } catch (err) {
      if (!this.reqAlive(e, s) || seq !== this.listSeq) { return; }
      this.error = mapError(err as Object, '记录暂时读取失败，请检查网络后重试。');
    } finally {
      if (this.reqAlive(e, s) && seq === this.listSeq) { this.loading = false; }
    }
  }
  private toggleExpand(itemId: number): void {
    this.getUIContext().getFocusController().clearFocus();
    if (this.expandedItemId === itemId) { this.clearExpand(); return; }
    this.playSeq++; this.playingKey = ''; this.playNotice = '';
    this.expandedItemId = itemId; this.expandedReady = false;
    this.expandedCols = []; this.expandedComments = []; this.expandedMoments = [];
    this.detailError = ''; this.renderTick++;
    this.loadItemDetail(itemId);
  }
  private async loadItemDetail(itemId: number): Promise<void> {
    if (!this.hasSession() || itemId <= 0) { return; }
    const e: number = this.epoch; const s: AccountSession = this.boundSession; const seq: number = ++this.detailSeq;
    this.detailLoading = true; this.detailError = ''; this.renderTick++;
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/memories/${itemId}`, Store.I.token);
      if (!this.reqAlive(e, s) || seq !== this.detailSeq || this.expandedItemId !== itemId) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const parsed: WorkMemory | undefined = obj !== undefined && obj !== null ? parseWork(obj['item']) : undefined;
      if (parsed !== undefined && parsed.item_id === itemId) {
        this.expandedCols = parsed.collections;
        this.expandedComments = parsed.comments;
        this.expandedMoments = parsed.moments;
        this.expandedReady = true; this.detailError = '';
      } else {
        this.expandedReady = false; this.detailError = '暂无这条作品的完整记录。';
      }
      this.renderTick++;
    } catch (err) {
      if (!this.reqAlive(e, s) || seq !== this.detailSeq || this.expandedItemId !== itemId) { return; }
      this.detailError = mapError(err as Object, '完整记录读取失败，请稍后重试。', true);
      this.renderTick++;
    } finally {
      if (this.reqAlive(e, s) && seq === this.detailSeq && this.expandedItemId === itemId) {
        this.detailLoading = false; this.renderTick++;
      }
    }
  }
  private async playMoment(itemId: number, m: MemoryMoment): Promise<void> {
    if (!this.hasSession() || this.playingKey.length > 0 || m.status !== 'matched') { return; }
    if (itemId <= 0 || m.source_id <= 0 || m.id < 0 || m.ms < 0) { return; }
    const isPick: boolean = m.kind === 'pick' && m.id === 0;
    const isRecord: boolean = (m.kind === 'annotation' || m.kind === 'chapter' || m.kind === 'segment') && m.id > 0;
    if (!isPick && !isRecord) { return; }
    const e: number = this.epoch; const s: AccountSession = this.boundSession; const seq: number = ++this.playSeq;
    this.playingKey = `${itemId}:${momentKey(m)}`; this.playNotice = ''; this.renderTick++;
    try {
      const body: PlayMemoryBody = { kind: m.kind, id: m.id, source_id: m.source_id, ms: m.ms };
      const raw: string = await httpPost(`${Store.I.user}/api/v1/memories/${itemId}/play`, Store.I.token, JSON.stringify(body));
      if (!this.reqAlive(e, s) || seq !== this.playSeq || this.expandedItemId !== itemId) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const ok: boolean = obj !== undefined && obj !== null && obj['ok'] === true
        && typeof obj['source_id'] === 'number' && (obj['source_id'] as number) === m.source_id
        && typeof obj['ms'] === 'number' && (obj['ms'] as number) === m.ms;
      if (ok) {
        this.playSeq++; this.playingKey = ''; this.renderTick++;
        const params: MemoryPlayRouteParams = { id: itemId, fileKey: `f${m.source_id}`, autoplay: true, position: m.ms / 1000 };
        router.pushUrl({ url: 'pages/DetailPage', params: params });
      } else {
        this.playNotice = playReasonText(obj !== undefined && obj !== null ? asStr(obj['reason']) : '');
        this.renderTick++;
      }
    } catch (err) {
      if (!this.reqAlive(e, s) || seq !== this.playSeq || this.expandedItemId !== itemId) { return; }
      if (err instanceof HttpError && (err.code === 401 || err.code === 403 || err.code === 409)) {
        if (err.code === 401) {
          this.playNotice = '登录状态已失效，请重新登录后再试。';
        } else if (err.code === 403) {
          this.playNotice = '当前账号无权打开该片段。';
        } else {
          this.playNotice = '片源版本已变动，请刷新并核对后再试。';
        }
      } else {
        this.playNotice = playReasonText('');
      }
      this.renderTick++;
    } finally {
      if (this.reqAlive(e, s) && seq === this.playSeq) { this.playingKey = ''; this.renderTick++; }
    }
  }
  private openDetail(itemId: number): void {
    this.getUIContext().getFocusController().clearFocus();
    if (itemId <= 0) { return; }
    this.playSeq++;
    const params: MemoryDetailRouteParams = { id: itemId };
    router.pushUrl({ url: 'pages/DetailPage', params: params });
  }
  private markPosterFailed(itemId: number): void {
    if (this.failedPosterIds.indexOf(itemId) < 0) {
      this.failedPosterIds = this.failedPosterIds.concat([itemId]);
      this.renderTick++;
    }
  }
  private summaryMeta(w: WorkMemory): string {
    const parts: string[] = [];
    if (w.comment_count > 0) { parts.push(`${w.comment_count} 条笔记`); }
    if (w.moment_count > 0) { parts.push(`${w.moment_count} 处片段`); }
    return parts.join(' · ');
  }
  private firstMomentPreview(w: WorkMemory): string {
    if (w.moments.length === 0) { return ''; }
    const m: MemoryMoment = w.moments[0];
    const kind: string = momentKindText(m.kind);
    const time: string = momentTimeText(m);
    const tail: string = w.match.length === 0 && m.body.length > 0 ? m.body : m.label;
    return tail.length > 0 ? `${kind} ${time} · ${tail}` : `${kind} ${time}`;
  }

  @Builder
  Chip(text: string, accent: boolean = false) {
    Text(text).fontSize(11).fontColor(accent ? Theme.ACCENT_INK : Theme.TEXT_DIM)
      .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).constraintSize({ maxWidth: 140 })
      .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 })
      .backgroundColor(accent ? Theme.accentAlpha(0.18) : Theme.CARD_HI)
      .border({ width: 0.5, color: accent ? Theme.inkAlpha(0.42) : Theme.STROKE })
      .borderRadius(Theme.R_PILL).margin({ right: 6, bottom: 5 })
  }

  @Builder
  StateBox(msg: string, sub: string, isErr: boolean, btn: string, onBtn: () => void) {
    Column({ space: 8 }) {
      Text(msg).fontSize(14).fontWeight(FontWeight.Medium).fontColor(isErr ? Theme.DANGER : Theme.TEXT).textAlign(TextAlign.Center)
      if (sub.length > 0) { Text(sub).fontSize(12).fontColor(Theme.TEXT_DIM).textAlign(TextAlign.Center).lineHeight(18) }
      if (btn.length > 0) {
        Text(btn).fontSize(13).fontWeight(FontWeight.Medium).fontColor(Theme.ON_ACCENT)
          .padding({ left: 18, right: 18, top: 8, bottom: 8 }).borderRadius(Theme.R_PILL)
          .linearGradient(Theme.ctaGradient()).onClick(() => { onBtn(); })
      }
    }.width('100%').padding({ left: 24, right: 24, top: 44, bottom: 44 }).alignItems(HorizontalAlign.Center)
  }

  @Builder
  MomentItem(itemId: number, m: MemoryMoment) {
    Column({ space: 5 }) {
      Row({ space: 6 }) {
        Text(momentKindText(m.kind))
          .fontSize(10.5)
          .fontWeight(FontWeight.Medium)
          .fontColor(m.kind === 'chapter' || m.kind === 'segment' ? Theme.ACCENT_INK : Theme.TEXT)
          .padding({ left: 6, right: 6, top: 2, bottom: 2 })
          .backgroundColor(m.kind === 'chapter' || m.kind === 'segment' ? Theme.accentAlpha(0.16) : Theme.CARD_HI)
          .border({ width: 0.5, color: m.kind === 'chapter' || m.kind === 'segment' ? Theme.inkAlpha(0.36) : Theme.STROKE })
          .borderRadius(Theme.R_PILL)
        Text(momentTimeText(m))
          .fontSize(11.5)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.ACCENT_INK)
          .fontFeature('"tnum" 1')
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)
        if (m.status === 'matched') {
          Text(this.playingKey === `${itemId}:${momentKey(m)}` ? '定位中…' : '回到这一幕')
            .fontSize(11).fontWeight(FontWeight.Medium).fontColor(Theme.ON_ACCENT)
            .maxLines(1)
            .padding({ left: 10, right: 10, top: 4, bottom: 4 }).borderRadius(Theme.R_PILL)
            .linearGradient(Theme.ctaGradient()).opacity(this.playingKey.length > 0 ? 0.55 : 1)
            .onClick(() => { this.playMoment(itemId, m); })
        } else {
          Text(statusBadgeText(m.status)).fontSize(10.5).fontColor(Theme.TEXT_FAINT)
            .maxLines(1)
            .padding({ left: 7, right: 7, top: 2.5, bottom: 2.5 }).backgroundColor(Theme.CARD)
            .border({ width: 0.5, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
        }
      }.width('100%').alignItems(VerticalAlign.Center)
      if (m.label.length > 0 || formatDate(m.at).length > 0) {
        Row({ space: 6 }) {
          if (m.label.length > 0) {
            Text(m.label).fontSize(11).fontColor(Theme.TEXT_DIM).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
          } else { Blank() }
          if (formatDate(m.at).length > 0) { Text(formatDate(m.at)).fontSize(10.5).fontColor(Theme.TEXT_FAINT) }
        }.width('100%').alignItems(VerticalAlign.Center)
      }
      if (m.body.length > 0) { Text(m.body).fontSize(12).fontColor(Theme.TEXT).lineHeight(17) }
      if (m.status !== 'matched') { Text(playReasonText(m.status)).fontSize(11).fontColor(Theme.TEXT_FAINT).lineHeight(16) }
    }.width('100%').padding(10).backgroundColor(Theme.alphaOf(Theme.BG, 0.45))
      .border({ width: 0.5, color: Theme.STROKE }).borderRadius(Theme.R_IMG).alignItems(HorizontalAlign.Start)
  }

  @Builder
  ExpandedPanel(w: WorkMemory) {
    Column({ space: 10 }) {
      Divider().color(Theme.STROKE).strokeWidth(0.5)
      if (this.detailLoading) {
        Text('正在读取完整记录…').fontSize(12).fontColor(Theme.TEXT_DIM).padding({ top: 6, bottom: 6 })
      } else if (this.detailError.length > 0) {
        Row({ space: 8 }) {
          Text(this.detailError).fontSize(12).fontColor(Theme.DANGER).layoutWeight(1)
          Text('重试').fontSize(11.5).fontColor(Theme.TEXT).padding({ left: 10, right: 10, top: 4, bottom: 4 })
            .backgroundColor(Theme.CARD_HI).border({ width: 0.5, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
            .onClick(() => { this.loadItemDetail(w.item_id); })
        }.width('100%')
      } else if (this.expandedReady) {
        if (this.expandedCols.length > 2) {
          Flex({ wrap: FlexWrap.Wrap }) {
            ForEach(this.expandedCols, (c: MemoryCollection) => { this.Chip(c.name, false) },
              (c: MemoryCollection, idx: number) => `ec-${c.id}-${idx}`)
          }.width('100%')
        }
        if (this.expandedComments.length > 0) {
          Column({ space: 6 }) {
            Text(`全部笔记（${this.expandedComments.length}）`).fontSize(11.5).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT_DIM)
            ForEach(this.expandedComments, (c: MemoryComment) => {
              Column({ space: 3 }) {
                Text(c.body).fontSize(12).fontColor(Theme.TEXT).lineHeight(18)
                if (formatDate(c.at).length > 0) { Text(formatDate(c.at)).fontSize(10.5).fontColor(Theme.TEXT_FAINT) }
              }.width('100%').padding(10).backgroundColor(Theme.alphaOf(Theme.BG, 0.45))
                .border({ width: 0.5, color: Theme.STROKE }).borderRadius(Theme.R_IMG).alignItems(HorizontalAlign.Start)
            }, (c: MemoryComment, idx: number) => `c-${c.id}-${idx}`)
          }.width('100%').alignItems(HorizontalAlign.Start)
        }
        if (this.expandedMoments.length > 0) {
          Column({ space: 6 }) {
            Text(`全部标记与片段（${this.expandedMoments.length}）`).fontSize(11.5).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT_DIM)
            ForEach(this.expandedMoments, (m: MemoryMoment) => { this.MomentItem(w.item_id, m) },
              (m: MemoryMoment) => `m-${momentKey(m)}-${this.renderTick}`)
          }.width('100%').alignItems(HorizontalAlign.Start)
        }
        if (this.expandedComments.length === 0 && this.expandedMoments.length === 0) {
          Text('仅保留收藏、评分或清单归类，暂无文字笔记与片段。').fontSize(12).fontColor(Theme.TEXT_FAINT)
        }
      }
      if (this.playNotice.length > 0) {
        Row({ space: 8 }) {
          Text(this.playNotice).fontSize(11.5).fontColor(Theme.TEXT_DIM).layoutWeight(1)
          Text('✕').fontSize(11.5).fontColor(Theme.TEXT_FAINT).onClick(() => { this.playNotice = ''; this.renderTick++; })
        }.width('100%').padding({ left: 10, right: 10, top: 7, bottom: 7 })
          .backgroundColor(Theme.CARD_HI).border({ width: 0.5, color: Theme.STROKE }).borderRadius(Theme.R_IMG)
      }
      Row() {
        Text('仅展示本人主动留下的记录').fontSize(11).fontColor(Theme.TEXT_FAINT)
        Blank()
        Text('收起').fontSize(12).fontColor(Theme.ACCENT_INK).padding({ left: 8, right: 4, top: 4, bottom: 4 })
          .onClick(() => { this.clearExpand(); })
      }.width('100%').alignItems(VerticalAlign.Center)
    }.width('100%').alignItems(HorizontalAlign.Start)
  }

  @Builder
  WorkCard(w: WorkMemory) {
    Column({ space: 8 }) {
      Row({ space: 10 }) {
        if (safePosterUrl(w.poster).length > 0 && this.failedPosterIds.indexOf(w.item_id) < 0) {
          Image(safePosterUrl(w.poster)).width(46).height(62).borderRadius(Theme.R_IMG).objectFit(ImageFit.Cover)
            .onError(() => { this.markPosterFailed(w.item_id); })
        }
        Column({ space: 4 }) {
          Text(w.title.length > 0 ? w.title : (w.number.length > 0 ? w.number : '未命名作品'))
            .fontSize(14).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT)
            .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).lineHeight(19)
          if (w.number.length > 0 && w.number !== w.title) {
            Text(w.number).fontSize(11.5).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT_INK).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          }
          Flex({ wrap: FlexWrap.Wrap }) {
            if (w.favorite) { this.Chip('已收藏', true) }
            if (w.score > 0) { this.Chip(`${w.score} / 5`, true) }
            ForEach(w.collections.slice(0, 2), (c: MemoryCollection) => { this.Chip(c.name, false) },
              (c: MemoryCollection, idx: number) => `col-${w.item_id}-${c.id}-${idx}`)
            if (w.collections.length > 2) { this.Chip(`+${w.collections.length - 2}`, false) }
          }.width('100%')
        }.layoutWeight(1).alignItems(HorizontalAlign.Start)
        Text('›').fontSize(18).fontColor(Theme.TEXT_FAINT).padding({ left: 4 })
      }.width('100%').alignItems(VerticalAlign.Top).onClick(() => { this.openDetail(w.item_id); })

      if (this.expandedItemId !== w.item_id && w.match.length > 0) {
        Text(`命中：${w.match}`).fontSize(12).fontColor(Theme.ACCENT_INK).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).lineHeight(17)
      }
      if (this.expandedItemId !== w.item_id) {
        if (w.match.length === 0 && w.comments.length > 0) {
          Text(w.comments[0].body).fontSize(12).fontColor(Theme.TEXT_DIM).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).lineHeight(17)
        }
        if (this.firstMomentPreview(w).length > 0) {
          Text(this.firstMomentPreview(w)).fontSize(11.5).fontColor(Theme.TEXT_FAINT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        }
      }
      Row({ space: 8 }) {
        if (this.summaryMeta(w).length > 0) { Text(this.summaryMeta(w)).fontSize(11).fontColor(Theme.TEXT_FAINT) }
        Blank()
        Text('作品详情').fontSize(11.5).fontColor(Theme.TEXT_DIM)
          .padding({ left: 10, right: 10, top: 5, bottom: 5 }).backgroundColor(Theme.CARD_HI)
          .border({ width: 0.5, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
          .onClick(() => { this.openDetail(w.item_id); })
        Text(this.expandedItemId === w.item_id ? '收起记录' : '完整记录')
          .fontSize(11.5).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT_INK)
          .padding({ left: 10, right: 10, top: 5, bottom: 5 }).backgroundColor(Theme.accentAlpha(0.18))
          .border({ width: 0.6, color: Theme.inkAlpha(0.45) }).borderRadius(Theme.R_PILL)
          .onClick(() => { this.toggleExpand(w.item_id); })
      }.width('100%').alignItems(VerticalAlign.Center)

      if (this.expandedItemId === w.item_id) { this.ExpandedPanel(w) }
    }.width('100%').padding(13).backgroundColor(Theme.CARD)
      .border({ width: 0.75, color: this.expandedItemId === w.item_id ? Theme.inkAlpha(0.45) : Theme.STROKE })
      .borderRadius(Theme.R_CARD).alignItems(HorizontalAlign.Start)
  }

  build() {
    Column() {
      Row({ space: 10 }) {
        Row() { Text('‹').fontSize(22).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT) }
          .width(36).height(36).borderRadius(18).justifyContent(FlexAlign.Center)
          .backgroundColor(Theme.CARD).border({ width: 0.75, color: Theme.STROKE }).onClick(() => { router.back(); })
        Column({ space: 2 }) {
          Text('我的观影记录').fontSize(Theme.T_TITLE).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT)
          Text(this.loaded ? `共 ${this.total} 部 · 搜清单、评价或批注` : '搜清单、评价或批注')
            .fontSize(Theme.T_META).fontColor(Theme.TEXT_FAINT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        }.alignItems(HorizontalAlign.Start).layoutWeight(1)
      }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: this.topInset + 8, bottom: 8 })

      if (!this.loggedOut) {
        Row({ space: 8 }) {
          Row({ space: 4 }) {
            TextInput({ placeholder: '片名 / 编号 / 清单 / 当年写的一句话', text: this.inputText })
              .layoutWeight(1).height(38).fontSize(12.5).fontColor(Theme.TEXT).placeholderColor(Theme.TEXT_FAINT)
              .caretColor(Theme.ACCENT).backgroundColor(Theme.CARD).padding({ left: 10, right: 6 })
              .maxLength(140).enterKeyType(EnterKeyType.Search)
              .onChange((v: string) => { this.inputText = v; })
              .onSubmit(() => { this.submitSearch(); })
            if (this.inputText.length > 0 || this.activeQuery.length > 0) {
              Text('✕').fontSize(13).fontColor(Theme.TEXT_FAINT).padding({ left: 6, right: 10, top: 8, bottom: 8 })
                .onClick(() => { this.clearSearch(); })
            }
          }.layoutWeight(1).backgroundColor(Theme.CARD).border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL).clip(true)
          Text('搜索').fontSize(12.5).fontWeight(FontWeight.Medium).fontColor(Theme.ON_ACCENT)
            .padding({ left: 14, right: 14, top: 9, bottom: 9 }).borderRadius(Theme.R_PILL)
            .linearGradient(Theme.ctaGradient()).opacity(this.loading ? 0.6 : 1)
            .onClick(() => { this.submitSearch(); })
        }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 10 }).alignItems(VerticalAlign.Center)
      }

      if (this.loggedOut) {
        Column() { this.StateBox('请先登录账号', '登录有效账号后可查看并检索你的观影记录。', false, '', () => {}) }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      } else if (this.loading && !this.loaded && this.items.length === 0) {
        Column() { this.StateBox('正在查找记录…', '', false, '', () => {}) }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      } else if (this.error.length > 0 && this.items.length === 0) {
        Column() { this.StateBox(this.error, '', true, '重试', () => { this.loadList(this.activeQuery, this.pageOffset); }) }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      } else if (this.items.length === 0) {
        Column() {
          if (this.activeQuery.length > 0) {
            this.StateBox(`未找到与「${this.activeQuery}」相关的记录`, '试试换一个词，或清空搜索查看全部。', false, '查看全部记录', () => { this.clearSearch(); })
          } else if (this.pageOffset > 0) {
            this.StateBox('当前页已无更多记录', '记录可能已更新，可回到第一页查看。', false, '回到第一页', () => { this.clearSearch(); })
          } else {
            this.StateBox('还没有观影记录', '收藏、评分、加入清单、写下评价或标记片段后，都能在这里找回原片。', false, '', () => {})
          }
        }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      } else {
        if (this.error.length > 0) {
          Row({ space: 8 }) {
            Text(this.error).fontSize(12).fontColor(Theme.DANGER).layoutWeight(1)
            Text('重试').fontSize(11.5).fontColor(Theme.TEXT).padding({ left: 10, right: 10, top: 4, bottom: 4 })
              .backgroundColor(Theme.CARD_HI).border({ width: 0.5, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
              .onClick(() => { this.loadList(this.activeQuery, this.pageOffset); })
          }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
        }
        List({ space: 10, scroller: this.scroller }) {
          ForEach(this.items, (w: WorkMemory) => { ListItem() { this.WorkCard(w) } },
            (w: WorkMemory) => `mem-${w.item_id}-${this.expandedItemId === w.item_id ? 1 : 0}-${this.renderTick}`)
        }.width('100%').layoutWeight(1).padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 12 + Theme.navInset() })
          .opacity(this.loading ? 0.72 : 1).scrollBar(BarState.Off)
      }

      if (!this.loggedOut && (this.pageOffset > 0 || this.nextOffset >= 0)) {
        Column() {
          Divider().color(Theme.STROKE).strokeWidth(0.6)
          Row({ space: 8 }) {
            Text('上一页').fontSize(12).fontColor(this.pageOffset > 0 ? Theme.TEXT : Theme.TEXT_FAINT)
              .padding({ left: 12, right: 12, top: 6, bottom: 6 }).backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
              .opacity(this.pageOffset === 0 || this.loading ? 0.4 : 1).onClick(() => { this.goPrev(); })
            Blank()
            Text(`第 ${this.offsetHistory.length + 1} 页 · 共 ${this.total} 部`).fontSize(11.5).fontColor(Theme.TEXT_DIM).fontFeature('"tnum" 1')
            Blank()
            Text('下一页').fontSize(12).fontColor(this.nextOffset >= 0 ? Theme.TEXT : Theme.TEXT_FAINT)
              .padding({ left: 12, right: 12, top: 6, bottom: 6 }).backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
              .opacity(this.nextOffset < 0 || this.loading ? 0.4 : 1).onClick(() => { this.goNext(); })
          }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 10, bottom: 10 + Theme.navInset() }).alignItems(VerticalAlign.Center)
        }.width('100%').backgroundColor(Theme.BG_RAISED)
      }
    }.width('100%').height('100%').backgroundColor(Theme.BG).expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
