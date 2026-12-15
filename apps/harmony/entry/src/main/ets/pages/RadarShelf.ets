import { router } from '@kit.ArkUI';
import { pasteboard } from '@kit.BasicServicesKit';
import { HttpError, httpGet, httpPost } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';

interface DetailRouteParams {
  id: number;
}

interface ShelfSectionOpt {
  key: string;
  label: string;
}

interface RadarShelfMatch {
  kind: string;
  target_value: string;
}

interface RadarShelfCounts {
  missing: number;
  wanted: number;
  folded: number;
  owned: number;
}

interface RadarShelfItem {
  number: string;
  title: string;
  studio: string;
  series: string;
  director: string;
  release_date: string;
  cover: string;
  radar_key: string;
  canonical_key: string;
  runtime_sec: number;
  item_id: number;
  actors: string[];
  tags: string[];
  matches: RadarShelfMatch[];
  owned: boolean;
  wanted: boolean;
  folded: boolean;
  enriched: boolean;
}

interface RadarShelfDetail {
  number: string;
  title: string;
  original_title: string;
  plot: string;
  studio: string;
  publisher: string;
  series: string;
  director: string;
  release_date: string;
  cover: string;
  radar_key: string;
  canonical_key: string;
  runtime_sec: number;
  item_id: number;
  actors: string[];
  tags: string[];
  matches: RadarShelfMatch[];
  stills: string[];
  sources: string[];
  owned: boolean;
  wanted: boolean;
  folded: boolean;
  enriched: boolean;
}

interface ParsedShelfList {
  items: RadarShelfItem[];
  counts: RadarShelfCounts;
  total: number;
  offset: number;
  limit: number;
  hasMore: boolean;
}

interface ParsedRefreshResult {
  status: string;
  item: RadarShelfDetail | undefined;
}

const SHELF_SECTIONS: ShelfSectionOpt[] = [
  { key: 'missing', label: '待入库' },
  { key: 'wanted', label: '想看' },
  { key: 'folded', label: '合集' },
  { key: 'owned', label: '已有片源' }
];

const SHELF_PAGE_LIMIT: number = 30;
const SHELF_QUERY_MAX: number = 120;

function emptyCounts(): RadarShelfCounts {
  return { missing: 0, wanted: 0, folded: 0, owned: 0 };
}

function asRecord(raw: Object | undefined): Record<string, Object> | undefined {
  if (raw === undefined || raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
    return undefined;
  }
  return raw as Record<string, Object>;
}

function readStr(obj: Record<string, Object>, key: string): string {
  const v: Object | undefined = obj[key];
  if (typeof v !== 'string') {
    return '';
  }
  return (v as string).trim();
}

function readNum(obj: Record<string, Object>, key: string): number {
  const v: Object | undefined = obj[key];
  if (typeof v === 'number' && isFinite(v as number)) {
    return v as number;
  }
  if (typeof v === 'string') {
    const n: number = Number(v as string);
    if (isFinite(n)) {
      return n;
    }
  }
  return 0;
}

function readBool(obj: Record<string, Object>, key: string): boolean {
  const v: Object | undefined = obj[key];
  return v === true;
}

function readStrList(obj: Record<string, Object>, key: string): string[] {
  const raw: Object | undefined = obj[key];
  if (!Array.isArray(raw)) {
    return [];
  }
  const arr: Object[] = raw as Object[];
  const out: string[] = [];
  for (let i = 0; i < arr.length; i++) {
    const entry: Object = arr[i];
    if (typeof entry === 'string') {
      const s: string = (entry as string).trim();
      if (s.length > 0 && out.indexOf(s) < 0) {
        out.push(s);
      }
    }
  }
  return out;
}

function readMatches(obj: Record<string, Object>, key: string): RadarShelfMatch[] {
  const raw: Object | undefined = obj[key];
  if (!Array.isArray(raw)) {
    return [];
  }
  const arr: Object[] = raw as Object[];
  const out: RadarShelfMatch[] = [];
  const seen: string[] = [];
  for (let i = 0; i < arr.length; i++) {
    const rec: Record<string, Object> | undefined = asRecord(arr[i]);
    if (rec === undefined) {
      continue;
    }
    const kind: string = readStr(rec, 'kind').toLowerCase();
    const target: string = readStr(rec, 'target_value');
    if (target.length === 0) {
      continue;
    }
    const dedupKey: string = `${kind}|${target}`;
    if (seen.indexOf(dedupKey) < 0) {
      seen.push(dedupKey);
      out.push({ kind: kind, target_value: target });
    }
  }
  return out;
}

function parseShelfItem(raw: Object | undefined): RadarShelfItem | undefined {
  const rec: Record<string, Object> | undefined = asRecord(raw);
  if (rec === undefined) {
    return undefined;
  }
  const num: string = readStr(rec, 'number');
  if (num.length === 0) {
    return undefined;
  }
  const itemId: number = Math.max(0, Math.floor(readNum(rec, 'item_id')));
  return {
    number: num,
    title: readStr(rec, 'title'),
    studio: readStr(rec, 'studio'),
    series: readStr(rec, 'series'),
    director: readStr(rec, 'director'),
    release_date: readStr(rec, 'release_date'),
    cover: readStr(rec, 'cover'),
    radar_key: readStr(rec, 'radar_key'),
    canonical_key: itemId > 0 ? readStr(rec, 'canonical_key') : '',
    runtime_sec: Math.max(0, Math.floor(readNum(rec, 'runtime_sec'))),
    item_id: itemId,
    actors: readStrList(rec, 'actors'),
    tags: readStrList(rec, 'tags'),
    matches: readMatches(rec, 'matches'),
    owned: readBool(rec, 'owned'),
    wanted: readBool(rec, 'wanted'),
    folded: readBool(rec, 'folded'),
    enriched: readBool(rec, 'enriched')
  };
}

function parseShelfDetail(raw: Object | undefined): RadarShelfDetail | undefined {
  const base: RadarShelfItem | undefined = parseShelfItem(raw);
  const rec: Record<string, Object> | undefined = asRecord(raw);
  if (base === undefined || rec === undefined) {
    return undefined;
  }
  return {
    number: base.number,
    title: base.title,
    original_title: readStr(rec, 'original_title'),
    plot: readStr(rec, 'plot'),
    studio: base.studio,
    publisher: readStr(rec, 'publisher'),
    series: base.series,
    director: base.director,
    release_date: base.release_date,
    cover: base.cover,
    radar_key: base.radar_key,
    canonical_key: base.canonical_key,
    runtime_sec: base.runtime_sec,
    item_id: base.item_id,
    actors: base.actors,
    tags: base.tags,
    matches: base.matches,
    stills: readStrList(rec, 'stills'),
    sources: readStrList(rec, 'sources'),
    owned: base.owned,
    wanted: base.wanted,
    folded: base.folded,
    enriched: base.enriched
  };
}

function itemToDetail(it: RadarShelfItem): RadarShelfDetail {
  return {
    number: it.number,
    title: it.title,
    original_title: '',
    plot: '',
    studio: it.studio,
    publisher: '',
    series: it.series,
    director: it.director,
    release_date: it.release_date,
    cover: it.cover,
    radar_key: it.radar_key,
    canonical_key: it.canonical_key,
    runtime_sec: it.runtime_sec,
    item_id: it.item_id,
    actors: it.actors.slice(),
    tags: it.tags.slice(),
    matches: it.matches.slice(),
    stills: [],
    sources: [],
    owned: it.owned,
    wanted: it.wanted,
    folded: it.folded,
    enriched: it.enriched
  };
}

function detailToItem(d: RadarShelfDetail): RadarShelfItem {
  return {
    number: d.number,
    title: d.title,
    studio: d.studio,
    series: d.series,
    director: d.director,
    release_date: d.release_date,
    cover: d.cover,
    radar_key: d.radar_key,
    canonical_key: d.item_id > 0 ? d.canonical_key : '',
    runtime_sec: d.runtime_sec,
    item_id: d.item_id,
    actors: d.actors.slice(),
    tags: d.tags.slice(),
    matches: d.matches.slice(),
    owned: d.owned,
    wanted: d.wanted,
    folded: d.folded,
    enriched: d.enriched
  };
}

function pickStr(nextVal: string, prevVal: string): string {
  return nextVal.length > 0 ? nextVal : prevVal;
}

function pickStrList(nextVal: string[], prevVal: string[]): string[] {
  return nextVal.length > 0 ? nextVal.slice() : prevVal.slice();
}

function pickMatches(nextVal: RadarShelfMatch[], prevVal: RadarShelfMatch[]): RadarShelfMatch[] {
  return nextVal.length > 0 ? nextVal.slice() : prevVal.slice();
}

function mergeDetailPreservingExisting(prev: RadarShelfDetail,
  incoming: RadarShelfDetail | undefined, trustStatusFlags: boolean): RadarShelfDetail {
  if (incoming === undefined) {
    return prev;
  }
  const mergedItemId: number = incoming.item_id > 0 ? incoming.item_id : prev.item_id;
  return {
    number: pickStr(incoming.number, prev.number),
    title: pickStr(incoming.title, prev.title),
    original_title: pickStr(incoming.original_title, prev.original_title),
    plot: pickStr(incoming.plot, prev.plot),
    studio: pickStr(incoming.studio, prev.studio),
    publisher: pickStr(incoming.publisher, prev.publisher),
    series: pickStr(incoming.series, prev.series),
    director: pickStr(incoming.director, prev.director),
    release_date: pickStr(incoming.release_date, prev.release_date),
    cover: pickStr(incoming.cover, prev.cover),
    radar_key: pickStr(incoming.radar_key, prev.radar_key),
    canonical_key: mergedItemId > 0 ? pickStr(incoming.canonical_key, prev.canonical_key) : '',
    runtime_sec: incoming.runtime_sec > 0 ? incoming.runtime_sec : prev.runtime_sec,
    item_id: mergedItemId,
    actors: pickStrList(incoming.actors, prev.actors),
    tags: pickStrList(incoming.tags, prev.tags),
    matches: pickMatches(incoming.matches, prev.matches),
    stills: pickStrList(incoming.stills, prev.stills),
    sources: pickStrList(incoming.sources, prev.sources),
    owned: trustStatusFlags ? (incoming.owned || mergedItemId > 0) : (incoming.owned || prev.owned || mergedItemId > 0),
    wanted: trustStatusFlags ? incoming.wanted : (incoming.wanted || prev.wanted),
    folded: trustStatusFlags ? incoming.folded : (incoming.folded || prev.folded),
    enriched: incoming.enriched || prev.enriched
  };
}

function parseShelfListResp(text: string): ParsedShelfList {
  const parsedObj: Object = JSON.parse(text) as Object;
  const root: Record<string, Object> | undefined = asRecord(parsedObj);
  if (root === undefined) {
    throw new Error('invalid_list_payload');
  }
  const items: RadarShelfItem[] = [];
  const rawItems: Object | undefined = root['items'];
  if (Array.isArray(rawItems)) {
    const arr: Object[] = rawItems as Object[];
    for (let i = 0; i < arr.length; i++) {
      const it: RadarShelfItem | undefined = parseShelfItem(arr[i]);
      if (it !== undefined) {
        items.push(it);
      }
    }
  }
  const countsRec: Record<string, Object> | undefined = asRecord(root['counts']);
  const counts: RadarShelfCounts = countsRec !== undefined ? {
    missing: Math.max(0, Math.floor(readNum(countsRec, 'missing'))),
    wanted: Math.max(0, Math.floor(readNum(countsRec, 'wanted'))),
    folded: Math.max(0, Math.floor(readNum(countsRec, 'folded'))),
    owned: Math.max(0, Math.floor(readNum(countsRec, 'owned')))
  } : emptyCounts();
  const total: number = Math.max(0, Math.floor(readNum(root, 'total')));
  const offset: number = Math.max(0, Math.floor(readNum(root, 'offset')));
  const limit: number = Math.max(1, Math.min(60, Math.floor(readNum(root, 'limit') || SHELF_PAGE_LIMIT)));
  const hasMore: boolean = readBool(root, 'has_more') && items.length > 0;
  return {
    items: items,
    counts: counts,
    total: total,
    offset: offset,
    limit: limit,
    hasMore: hasMore
  };
}

function parseRefreshResp(text: string): ParsedRefreshResult {
  const parsedObj: Object = JSON.parse(text) as Object;
  const root: Record<string, Object> | undefined = asRecord(parsedObj);
  if (root === undefined) {
    throw new Error('invalid_refresh_payload');
  }
  const status: string = readStr(root, 'status').toLowerCase();
  const detail: RadarShelfDetail | undefined = parseShelfDetail(root['item']);
  return { status: status, item: detail };
}

function formatRuntime(sec: number): string {
  if (!isFinite(sec) || sec <= 0) {
    return '';
  }
  const mins: number = Math.round(sec / 60);
  if (mins <= 0) {
    return `${Math.max(1, Math.floor(sec))} 秒`;
  }
  return `${mins} 分钟`;
}

function formatMatchLabel(m: RadarShelfMatch): string {
  const k: string = m.kind.trim().toLowerCase();
  const v: string = m.target_value.trim();
  if (v.length === 0) {
    return '';
  }
  if (k === 'actor') {
    return `关注演员 · ${v}`;
  }
  if (k === 'keyword') {
    return `关注词 · ${v}`;
  }
  if (k === 'studio' || k === 'maker') {
    return `关注制作商 · ${v}`;
  }
  if (k === 'series') {
    return `关注系列 · ${v}`;
  }
  if (k === 'director') {
    return `关注导演 · ${v}`;
  }
  if (k === 'tag') {
    return `关注标签 · ${v}`;
  }
  return v;
}

@Component
export struct RadarShelf {
  @Prop @Watch('onHostActiveChanged') hostActive: boolean = true;
  @Prop @Watch('onBackSignal') backSignal: number = 0;
  onClose: () => void = (): void => {};

  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('averaUserName') @Watch('onAccountStorageChanged') storeUserName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountStorageChanged') storeUserRole: string = '';
  @StorageProp('averaIsAdmin') storeIsAdmin: boolean = false;

  @State section: string = 'missing';
  @State queryInput: string = '';
  @State appliedQuery: string = '';
  @State items: RadarShelfItem[] = [];
  @State counts: RadarShelfCounts = emptyCounts();
  @State countsLoaded: boolean = false;
  @State total: number = 0;
  @State hasMore: boolean = false;
  @State loading: boolean = false;
  @State loadingMore: boolean = false;
  @State refreshingList: boolean = false;
  @State viewMode: string = 'ready';
  @State listInlineError: string = '';
  @State loadMoreError: string = '';

  @State activeNumber: string = '';
  @State activeDetail: RadarShelfDetail | undefined = undefined;
  @State detailLoading: boolean = false;
  @State detailError: string = '';
  @State detailForbidden: boolean = false;
  @State confirmRefresh: boolean = false;
  @State refreshingItem: boolean = false;
  @State refreshNotice: string = '';
  @State refreshNoticeTone: string = 'normal';

  @State imgStateTick: number = 0;
  @State toast: string = '';

  private alive: boolean = false;
  private boundSession: AccountSession | undefined = undefined;
  private boundSessionKey: string = '';
  private listSeq: number = 0;
  private detailSeq: number = 0;
  private refreshSeq: number = 0;
  private searchTimer: number = -1;
  private toastTimer: number = -1;
  private nextOffset: number = 0;
  private interruptedDetailNumber: string = '';
  private imgFailStage: Map<string, number> = new Map<string, number>();

  aboutToAppear(): void {
    this.alive = true;
    this.syncSessionAndLoad(true);
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.invalidatePendingWork();
    this.clearPrivateData('ready', true);
  }

  private onHostActiveChanged(): void {
    if (!this.alive) {
      return;
    }
    if (!this.hostActive) {
      if (this.detailLoading && this.activeNumber.length > 0) {
        this.interruptedDetailNumber = this.activeNumber;
      }
      this.invalidatePendingWork();
      this.loading = false;
      this.loadingMore = false;
      this.refreshingList = false;
      this.detailLoading = false;
      this.refreshingItem = false;
      return;
    }
    this.syncSessionAndLoad(false);
    if (this.interruptedDetailNumber.length > 0 && this.interruptedDetailNumber === this.activeNumber
      && this.viewMode === 'ready' && this.hasAccount() && !this.isDemoMode()) {
      const resumeNum: string = this.interruptedDetailNumber;
      this.interruptedDetailNumber = '';
      this.fetchDetail(resumeNum);
    } else {
      this.interruptedDetailNumber = '';
    }
  }

  private onAccountStorageChanged(): void {
    if (!this.alive) {
      return;
    }
    if (!this.canAdminRefresh()) {
      this.confirmRefresh = false;
      this.refreshSeq++;
      this.refreshingItem = false;
    }
    this.syncSessionAndLoad(false);
  }

  private onBackSignal(): void {
    if (!this.alive || this.backSignal <= 0) {
      return;
    }
    if (this.confirmRefresh) {
      if (!this.refreshingItem) {
        this.confirmRefresh = false;
      }
      return;
    }
    if (this.activeNumber.length > 0) {
      this.closeDetail();
      return;
    }
    this.onClose();
  }

  private isDemoMode(): boolean {
    if (Store.I.me !== undefined) {
      const role: string = (Store.I.me.role || '').trim().toLowerCase();
      if (role === 'demo' || role === 'guest') {
        return true;
      }
    }
    return false;
  }

  private hasAccount(): boolean {
    const base: string = Store.I.user.trim();
    return Store.I.ready && (base.startsWith('http://') || base.startsWith('https://'))
      && Store.I.token.trim().length > 0;
  }

  private canAdminRefresh(): boolean {
    if (!this.hasAccount() || this.isDemoMode()) {
      return false;
    }
    if (Store.I.me !== undefined) {
      return Store.I.me.role === 'admin';
    }
    return this.storeIsAdmin && Store.I.isAdmin();
  }

  private currentSessionKey(): string {
    const base: string = Store.I.user.trim();
    const uid: number = Store.I.me !== undefined ? Store.I.me.user_id : 0;
    const uname: string = Store.I.me !== undefined ? Store.I.me.username : '';
    const role: string = Store.I.me !== undefined ? Store.I.me.role : '';
    const tokHash: string = Store.I.captureSession().tokenHash;
    return `${base}|${Store.I.serverId}|${uid}|${uname}|${role}|${tokHash}|${this.isDemoMode() ? 1 : 0}`;
  }

  private isCapturedSessionValid(session: AccountSession, key: string): boolean {
    return this.alive && this.hostActive && this.hasAccount() && !this.isDemoMode()
      && Store.I.isSessionCurrent(session) && this.currentSessionKey() === key;
  }

  private clearTimers(): void {
    if (this.searchTimer >= 0) {
      clearTimeout(this.searchTimer);
      this.searchTimer = -1;
    }
    if (this.toastTimer >= 0) {
      clearTimeout(this.toastTimer);
      this.toastTimer = -1;
    }
  }

  private invalidatePendingWork(): void {
    this.listSeq++;
    this.detailSeq++;
    this.refreshSeq++;
    this.clearTimers();
  }

  private clearPrivateData(nextMode: string, clearQuery: boolean): void {
    this.invalidatePendingWork();
    this.items = [];
    this.counts = emptyCounts();
    this.countsLoaded = false;
    this.total = 0;
    this.nextOffset = 0;
    this.hasMore = false;
    this.interruptedDetailNumber = '';
    this.loading = false;
    this.loadingMore = false;
    this.refreshingList = false;
    this.listInlineError = '';
    this.loadMoreError = '';
    this.activeNumber = '';
    this.activeDetail = undefined;
    this.detailLoading = false;
    this.detailError = '';
    this.detailForbidden = false;
    this.confirmRefresh = false;
    this.refreshingItem = false;
    this.refreshNotice = '';
    this.refreshNoticeTone = 'normal';
    this.toast = '';
    this.imgFailStage.clear();
    this.imgStateTick++;
    if (clearQuery) {
      this.queryInput = '';
      this.appliedQuery = '';
      this.section = 'missing';
    }
    this.viewMode = nextMode;
  }

  private syncSessionAndLoad(forceLoad: boolean): void {
    if (this.isDemoMode()) {
      this.boundSession = undefined;
      this.boundSessionKey = '';
      this.clearPrivateData('demo', true);
      return;
    }
    if (!this.hasAccount()) {
      this.boundSession = undefined;
      this.boundSessionKey = '';
      this.clearPrivateData('unauth', true);
      return;
    }
    const nextKey: string = this.currentSessionKey();
    const sessionChanged: boolean = this.boundSession === undefined
      || !Store.I.isSessionCurrent(this.boundSession)
      || this.boundSessionKey !== nextKey;
    if (sessionChanged) {
      this.clearPrivateData('ready', true);
      this.boundSession = Store.I.captureSession();
      this.boundSessionKey = nextKey;
      if (this.hostActive) {
        this.loadList(false, false);
      }
      return;
    }
    if (this.hostActive && (forceLoad || (!this.countsLoaded && this.items.length === 0
      && this.viewMode === 'ready' && !this.loading))) {
      this.loadList(false, false);
    }
  }

  private flash(msg: string): void {
    if (this.toastTimer >= 0) {
      clearTimeout(this.toastTimer);
    }
    this.toast = msg;
    this.toastTimer = setTimeout(() => {
      this.toast = '';
      this.toastTimer = -1;
    }, 2200);
  }

  private handleStateAction(actionKind: string): void {
    if (actionKind === 'close') {
      this.onClose();
    } else if (actionKind === 'retry_list') {
      this.loadList(false, false);
    } else if (actionKind === 'clear_search') {
      this.clearSearch();
    } else if (actionKind === 'close_detail') {
      this.closeDetail();
    }
  }

  private normalizeImageRaw(raw: string): string {
    const s: string = raw.trim();
    if (s.length === 0) {
      return '';
    }
    // The shelf only returns server-signed image paths.
    return s.startsWith('/api/') || s.startsWith('/img/') ? s : '';
  }

  private resolveImageSrc(raw: string): string {
    const tick: number = this.imgStateTick;
    if (tick < 0) {
      return '';
    }
    const norm: string = this.normalizeImageRaw(raw);
    if (norm.length === 0) {
      return '';
    }
    const stage: number = this.imgFailStage.get(norm) || 0;
    if (stage >= 2) {
      return '';
    }
    const cached: string = Store.I.img(norm);
    const plain: string = Store.I.imgPlain(norm);
    if (stage === 0) {
      return cached.length > 0 ? cached : plain;
    }
    if (plain.length > 0 && plain !== cached) {
      return plain;
    }
    return '';
  }

  private onImageLoadError(raw: string): void {
    const norm: string = this.normalizeImageRaw(raw);
    if (norm.length === 0) {
      return;
    }
    const cur: number = this.imgFailStage.get(norm) || 0;
    const cached: string = Store.I.img(norm);
    const plain: string = Store.I.imgPlain(norm);
    const next: number = (cur === 0 && plain.length > 0 && plain !== cached) ? 1 : 2;
    if (next !== cur) {
      this.imgFailStage.set(norm, next);
      this.imgStateTick++;
    }
  }

  private visibleStillsOf(detail: RadarShelfDetail): string[] {
    const out: string[] = [];
    for (let i = 0; i < detail.stills.length; i++) {
      const raw: string = detail.stills[i];
      if (this.resolveImageSrc(raw).length > 0) {
        out.push(raw);
      }
    }
    return out;
  }

  private copyNumber(num: string): void {
    const clean: string = num.trim();
    if (clean.length === 0) {
      return;
    }
    try {
      const data = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, clean);
      pasteboard.getSystemPasteboard().setDataSync(data);
      this.flash(`已复制 ${clean}`);
    } catch (_e) {
      this.flash(`番号：${clean}`);
    }
  }

  private openLibraryDetail(itemId: number): void {
    const id: number = Math.floor(itemId);
    if (!isFinite(id) || id <= 0) {
      return;
    }
    const params: DetailRouteParams = { id: id };
    try {
      router.pushUrl({ url: 'pages/DetailPage', params: params });
    } catch (_e) {
      this.flash('暂时无法打开片库详情');
    }
  }

  private countForSection(key: string): number {
    if (key === 'missing') {
      return this.counts.missing;
    }
    if (key === 'wanted') {
      return this.counts.wanted;
    }
    if (key === 'folded') {
      return this.counts.folded;
    }
    if (key === 'owned') {
      return this.counts.owned;
    }
    return 0;
  }

  private sectionLabelOf(key: string): string {
    for (let i = 0; i < SHELF_SECTIONS.length; i++) {
      if (SHELF_SECTIONS[i].key === key) {
        return SHELF_SECTIONS[i].label;
      }
    }
    return '待入库';
  }

  private statusBadgeText(it: RadarShelfItem): string {
    if (it.owned) {
      return '已有片源';
    }
    if (it.folded) {
      return '合集';
    }
    if (it.wanted) {
      return '想看';
    }
    return '待入库';
  }

  private statusBadgeBg(it: RadarShelfItem): string {
    if (it.owned) {
      return Theme.accentAlpha(0.2);
    }
    if (it.folded) {
      return Theme.alphaOf(Theme.GOLD, 0.16);
    }
    if (it.wanted) {
      return Theme.alphaOf(Theme.ACCENT2, 0.22);
    }
    return Theme.STROKE;
  }

  private statusBadgeFg(it: RadarShelfItem): string {
    if (it.owned) {
      return Theme.ACCENT_INK;
    }
    if (it.folded) {
      return Theme.GOLD;
    }
    if (it.wanted) {
      return Theme.ACCENT_INK;
    }
    return Theme.TEXT_DIM;
  }

  private selectSection(nextSection: string): void {
    if (this.section === nextSection && this.viewMode === 'ready' && this.listInlineError.length === 0) {
      return;
    }
    this.section = nextSection;
    this.listInlineError = '';
    this.loadMoreError = '';
    this.loadList(false, false);
  }

  private onQueryChanged(val: string): void {
    const trimmedMax: string = val.length > SHELF_QUERY_MAX ? val.substring(0, SHELF_QUERY_MAX) : val;
    this.queryInput = trimmedMax;
    if (this.searchTimer >= 0) {
      clearTimeout(this.searchTimer);
      this.searchTimer = -1;
    }
    if (this.viewMode === 'demo' || this.viewMode === 'unauth') {
      return;
    }
    this.searchTimer = setTimeout(() => {
      this.searchTimer = -1;
      if (!this.alive || !this.hostActive) {
        return;
      }
      const nextQ: string = this.queryInput.trim().substring(0, SHELF_QUERY_MAX);
      if (nextQ !== this.appliedQuery) {
        this.appliedQuery = nextQ;
        this.loadList(false, false);
      }
    }, 350);
  }

  private submitSearch(): void {
    if (this.searchTimer >= 0) {
      clearTimeout(this.searchTimer);
      this.searchTimer = -1;
    }
    if (this.viewMode === 'demo' || this.viewMode === 'unauth') {
      return;
    }
    const nextQ: string = this.queryInput.trim().substring(0, SHELF_QUERY_MAX);
    this.queryInput = nextQ;
    this.appliedQuery = nextQ;
    this.loadList(false, false);
  }

  private clearSearch(): void {
    if (this.searchTimer >= 0) {
      clearTimeout(this.searchTimer);
      this.searchTimer = -1;
    }
    this.queryInput = '';
    if (this.appliedQuery.length > 0) {
      this.appliedQuery = '';
      this.loadList(false, false);
    }
  }

  private appendUniqueItems(existing: RadarShelfItem[], incoming: RadarShelfItem[]): RadarShelfItem[] {
    const out: RadarShelfItem[] = existing.slice();
    const seen: string[] = [];
    for (let i = 0; i < out.length; i++) {
      seen.push(out[i].number);
    }
    for (let i = 0; i < incoming.length; i++) {
      const it: RadarShelfItem = incoming[i];
      if (seen.indexOf(it.number) < 0) {
        seen.push(it.number);
        out.push(it);
      }
    }
    return out;
  }

  private syncDetailIntoList(detail: RadarShelfDetail): void {
    const updatedItem: RadarShelfItem = detailToItem(detail);
    const next: RadarShelfItem[] = [];
    let replaced: boolean = false;
    for (let i = 0; i < this.items.length; i++) {
      if (this.items[i].number === detail.number) {
        next.push(updatedItem);
        replaced = true;
      } else {
        next.push(this.items[i]);
      }
    }
    if (replaced) {
      this.items = next;
    }
  }

  private async loadList(append: boolean, preserveOnFail: boolean): Promise<void> {
    if (this.isDemoMode()) {
      this.clearPrivateData('demo', true);
      return;
    }
    if (!this.hasAccount()) {
      this.clearPrivateData('unauth', true);
      return;
    }
    if (append && (this.loadingMore || this.loading || !this.hasMore)) {
      return;
    }
    const session: AccountSession = Store.I.captureSession();
    const sessionKey: string = this.currentSessionKey();
    this.boundSession = session;
    this.boundSessionKey = sessionKey;

    const seq: number = ++this.listSeq;
    const reqSection: string = this.section;
    const reqQuery: string = this.appliedQuery.trim().substring(0, SHELF_QUERY_MAX);
    const reqOffset: number = append ? this.nextOffset : 0;

    if (append) {
      this.loadingMore = true;
      this.loadMoreError = '';
    } else if (preserveOnFail && this.items.length > 0) {
      this.refreshingList = true;
      this.listInlineError = '';
    } else {
      this.loading = true;
      this.listInlineError = '';
      this.loadMoreError = '';
      this.viewMode = 'ready';
    }

    try {
      let qs: string = `section=${encodeURIComponent(reqSection)}&offset=${reqOffset}&limit=${SHELF_PAGE_LIMIT}`;
      if (reqQuery.length > 0) {
        qs = `${qs}&q=${encodeURIComponent(reqQuery)}`;
      }
      const raw: string = await httpGet(`${Store.I.user}/api/v1/radar/shelf?${qs}`, Store.I.token);
      if (!this.isCapturedSessionValid(session, sessionKey)) {
        this.syncSessionAndLoad(false);
        return;
      }
      if (seq !== this.listSeq || reqSection !== this.section || reqQuery !== this.appliedQuery) {
        return;
      }
      const parsed: ParsedShelfList = parseShelfListResp(raw);
      this.counts = parsed.counts;
      this.countsLoaded = true;
      this.total = parsed.total;
      const computedNext: number = parsed.offset + parsed.items.length;
      if (append) {
        const merged: RadarShelfItem[] = this.appendUniqueItems(this.items, parsed.items);
        const advanced: boolean = computedNext > reqOffset && merged.length > this.items.length;
        this.items = merged;
        this.nextOffset = Math.max(this.nextOffset, computedNext);
        this.hasMore = parsed.hasMore && advanced && (parsed.total === 0 || merged.length < parsed.total);
      } else {
        this.items = parsed.items;
        this.nextOffset = computedNext;
        this.hasMore = parsed.hasMore && computedNext > 0 && (parsed.total === 0 || parsed.items.length < parsed.total);
      }
      this.viewMode = 'ready';
      this.listInlineError = '';
      this.loadMoreError = '';
    } catch (e) {
      if (!this.isCapturedSessionValid(session, sessionKey)) {
        this.syncSessionAndLoad(false);
        return;
      }
      if (seq !== this.listSeq || reqSection !== this.section || reqQuery !== this.appliedQuery) {
        return;
      }
      const code: number = (e instanceof HttpError) ? e.code : -1;
      if (code === 401) {
        this.clearPrivateData('unauth', true);
        return;
      }
      if (code === 403) {
        this.clearPrivateData('forbidden', false);
        return;
      }
      if (append) {
        this.loadMoreError = '加载更多失败，请稍后重试';
      } else if (preserveOnFail && this.items.length > 0) {
        this.listInlineError = '刷新失败，当前保留已加载内容';
      } else {
        this.items = [];
        this.total = 0;
        this.hasMore = false;
        this.viewMode = 'error';
      }
    } finally {
      if (this.alive && seq === this.listSeq) {
        this.loading = false;
        this.loadingMore = false;
        this.refreshingList = false;
      }
    }
  }

  private openDetail(it: RadarShelfItem): void {
    if (this.isDemoMode() || !this.hasAccount()) {
      this.syncSessionAndLoad(false);
      return;
    }
    this.activeNumber = it.number;
    this.activeDetail = itemToDetail(it);
    this.detailError = '';
    this.detailForbidden = false;
    this.confirmRefresh = false;
    this.refreshingItem = false;
    this.refreshNotice = '';
    this.refreshNoticeTone = 'normal';
    this.refreshSeq++;
    this.fetchDetail(it.number);
  }

  private closeDetail(): void {
    this.detailSeq++;
    this.refreshSeq++;
    this.activeNumber = '';
    this.activeDetail = undefined;
    this.detailLoading = false;
    this.detailError = '';
    this.detailForbidden = false;
    this.confirmRefresh = false;
    this.refreshingItem = false;
    this.refreshNotice = '';
    this.refreshNoticeTone = 'normal';
  }

  private async fetchDetail(targetNumber: string): Promise<void> {
    if (this.isDemoMode() || !this.hasAccount()) {
      this.syncSessionAndLoad(false);
      return;
    }
    const session: AccountSession = Store.I.captureSession();
    const sessionKey: string = this.currentSessionKey();
    const seq: number = ++this.detailSeq;
    this.detailLoading = true;
    this.detailError = '';
    this.detailForbidden = false;

    try {
      const encoded: string = encodeURIComponent(targetNumber);
      const raw: string = await httpGet(`${Store.I.user}/api/v1/radar/shelf/${encoded}`, Store.I.token);
      if (!this.isCapturedSessionValid(session, sessionKey)) {
        this.syncSessionAndLoad(false);
        return;
      }
      if (seq !== this.detailSeq || this.activeNumber !== targetNumber) {
        return;
      }
      const rawObj: Object = JSON.parse(raw) as Object;
      let parsed: RadarShelfDetail | undefined = parseShelfDetail(rawObj);
      if (parsed === undefined) {
        const rec: Record<string, Object> | undefined = asRecord(rawObj);
        if (rec !== undefined) {
          parsed = parseShelfDetail(rec['item']);
        }
      }
      if (parsed === undefined || parsed.number !== targetNumber) {
        throw new Error('invalid_detail_payload');
      }
      this.activeDetail = parsed;
      this.syncDetailIntoList(parsed);
      this.detailError = '';
    } catch (e) {
      if (!this.isCapturedSessionValid(session, sessionKey)) {
        this.syncSessionAndLoad(false);
        return;
      }
      if (seq !== this.detailSeq || this.activeNumber !== targetNumber) {
        return;
      }
      const code: number = (e instanceof HttpError) ? e.code : -1;
      if (code === 401) {
        this.clearPrivateData('unauth', true);
        return;
      }
      if (code === 404) {
        this.closeDetail();
        this.items = this.items.filter((row: RadarShelfItem) => row.number !== targetNumber);
        this.loadList(false, true);
        this.flash('该作品已不在订阅资料中');
        return;
      }
      if (code === 403) {
        this.detailForbidden = true;
        return;
      }
      this.detailError = '完整资料读取失败，当前展示已有信息';
    } finally {
      if (this.alive && seq === this.detailSeq) {
        this.detailLoading = false;
      }
    }
  }

  private async runAdminRefresh(): Promise<void> {
    if (!this.canAdminRefresh() || this.refreshingItem || this.activeDetail === undefined) {
      this.confirmRefresh = false;
      return;
    }
    const targetNumber: string = this.activeDetail.number;
    const session: AccountSession = Store.I.captureSession();
    const sessionKey: string = this.currentSessionKey();
    const seq: number = ++this.refreshSeq;

    this.confirmRefresh = false;
    this.refreshingItem = true;
    this.refreshNotice = '';
    this.refreshNoticeTone = 'normal';

    try {
      const encoded: string = encodeURIComponent(targetNumber);
      const raw: string = await httpPost(`${Store.I.user}/api/v1/radar/shelf/${encoded}/refresh`,
        Store.I.token, '{}', 30000);
      if (!this.isCapturedSessionValid(session, sessionKey)) {
        this.syncSessionAndLoad(false);
        return;
      }
      if (seq !== this.refreshSeq || this.activeNumber !== targetNumber || this.activeDetail === undefined) {
        return;
      }
      const res: ParsedRefreshResult = parseRefreshResp(raw);
      if (res.item !== undefined && res.item.number !== targetNumber) {
        throw new Error('invalid_detail_payload');
      }
      const trustFlags: boolean = res.status === 'ok' || res.status === 'arrived';
      const merged: RadarShelfDetail = mergeDetailPreservingExisting(this.activeDetail, res.item, trustFlags);
      this.activeDetail = merged;
      this.syncDetailIntoList(merged);

      if (res.status === 'ok') {
        this.refreshNotice = '已从已配置资料站补全资料';
        this.refreshNoticeTone = 'normal';
      } else if (res.status === 'partial') {
        this.refreshNotice = '已补充部分资料，原有信息已保留';
        this.refreshNoticeTone = 'warn';
      } else if (res.status === 'arrived') {
        this.refreshNotice = merged.item_id > 0 ? '片库已有对应条目，可直接前往查看' : '作品状态已更新';
        this.refreshNoticeTone = 'normal';
      } else if (res.status === 'empty') {
        this.refreshNotice = '资料站暂未查到更多内容，已保留原资料';
        this.refreshNoticeTone = 'warn';
      } else if (res.status === 'offline') {
        this.refreshNotice = '已配置资料站暂不可用，已保留原资料，请稍后重试';
        this.refreshNoticeTone = 'warn';
      } else {
        this.refreshNotice = '已完成资料检查，原有信息已保留';
        this.refreshNoticeTone = 'normal';
      }
    } catch (e) {
      if (!this.isCapturedSessionValid(session, sessionKey)) {
        this.syncSessionAndLoad(false);
        return;
      }
      if (seq !== this.refreshSeq || this.activeNumber !== targetNumber) {
        return;
      }
      const code: number = (e instanceof HttpError) ? e.code : -1;
      if (code === 401) {
        this.clearPrivateData('unauth', true);
        return;
      }
      if (code === 404) {
        this.closeDetail();
        this.items = this.items.filter((row: RadarShelfItem) => row.number !== targetNumber);
        this.loadList(false, true);
        this.flash('该作品已不在订阅资料中');
        return;
      }
      if (code === 403) {
        this.refreshNotice = '仅管理员可补充作品资料，已保留原资料';
        this.refreshNoticeTone = 'error';
      } else {
        this.refreshNotice = '补资料失败或超时，已保留原资料，可稍后重试';
        this.refreshNoticeTone = 'error';
      }
    } finally {
      if (this.alive && seq === this.refreshSeq) {
        this.refreshingItem = false;
      }
    }
  }

  private emptyListTitle(): string {
    if (this.appliedQuery.length > 0) {
      return '没有找到匹配作品';
    }
    if (this.section === 'wanted') {
      return '暂无想看的未入库作品';
    }
    if (this.section === 'folded') {
      return '暂无合集作品';
    }
    if (this.section === 'owned') {
      return '暂无已有片源的订阅作品';
    }
    return '暂无待入库的订阅作品';
  }

  private emptyListSub(): string {
    if (this.appliedQuery.length > 0) {
      return '可以更换关键词，或切换其他分组查看';
    }
    return '可切换上方分组，或稍后刷新查看最新订阅资料';
  }

  private cardSubtitleOf(it: RadarShelfItem): string {
    const parts: string[] = [];
    if (it.actors.length > 0) {
      const shown: string = it.actors.length > 2
        ? `${it.actors[0]} / ${it.actors[1]} 等`
        : it.actors.join(' / ');
      parts.push(shown);
    }
    if (it.studio.length > 0) {
      parts.push(it.studio);
    }
    const rt: string = formatRuntime(it.runtime_sec);
    if (rt.length > 0) {
      parts.push(rt);
    }
    return parts.join(' · ');
  }

  @Builder
  StateView(title: string, sub: string, actionLabel: string, actionKind: string) {
    Column({ space: 10 }) {
      Text(title)
        .fontSize(15)
        .fontWeight(FontWeight.Medium)
        .fontColor(Theme.TEXT)
        .textAlign(TextAlign.Center)
      Text(sub)
        .fontSize(12.5)
        .fontColor(Theme.TEXT_DIM)
        .textAlign(TextAlign.Center)
        .padding({ left: 20, right: 20 })
      if (actionLabel.length > 0 && actionKind.length > 0) {
        Text(actionLabel)
          .fontSize(12.5)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.ACCENT_INK)
          .padding({ left: 16, right: 16, top: 8, bottom: 8 })
          .backgroundColor(Theme.accentAlpha(0.18))
          .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
          .borderRadius(Theme.R_PILL)
          .margin({ top: 4 })
          .onClick(() => { this.handleStateAction(actionKind); })
      }
    }
    .width('100%')
    .layoutWeight(1)
    .justifyContent(FlexAlign.Center)
    .alignItems(HorizontalAlign.Center)
    .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 32 })
  }

  @Builder
  ShelfCard(it: RadarShelfItem) {
    Column({ space: 8 }) {
      Row({ space: 10 }) {
        if (this.resolveImageSrc(it.cover).length > 0) {
          Image(this.resolveImageSrc(it.cover))
            .width(96)
            .height(66)
            .objectFit(ImageFit.Cover)
            .borderRadius(Theme.R_IMG)
            .backgroundColor(Theme.BG_RAISED)
            .flexShrink(0)
            .onError(() => { this.onImageLoadError(it.cover); })
        } else {
          Column() {
            Text(it.number)
              .fontSize(11)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT_FAINT)
              .fontFeature('"tnum" 1')
              .maxLines(2)
              .textAlign(TextAlign.Center)
              .padding({ left: 6, right: 6 })
          }
          .width(96)
          .height(66)
          .borderRadius(Theme.R_IMG)
          .backgroundColor(Theme.BG_RAISED)
          .border({ width: 0.6, color: Theme.STROKE })
          .justifyContent(FlexAlign.Center)
          .alignItems(HorizontalAlign.Center)
          .flexShrink(0)
        }

        Column({ space: 4 }) {
          Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween, alignItems: ItemAlign.Center }) {
            Text(it.number)
              .fontSize(12.5)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.ACCENT_INK)
              .fontFeature('"tnum" 1')
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .margin({ right: 6 })
            Text(this.statusBadgeText(it))
              .fontSize(10)
              .fontWeight(FontWeight.Medium)
              .fontColor(this.statusBadgeFg(it))
              .padding({ left: 7, right: 7, top: 2, bottom: 2 })
              .backgroundColor(this.statusBadgeBg(it))
              .borderRadius(Theme.R_PILL)
              .maxLines(1)
          }
          .width('100%')

          Text(it.title.length > 0 ? it.title : it.number)
            .fontSize(13)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')

          if (this.cardSubtitleOf(it).length > 0) {
            Text(this.cardSubtitleOf(it))
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .width('100%')
          }

          if (it.release_date.length > 0) {
            Text(it.release_date)
              .fontSize(10.5)
              .fontColor(Theme.TEXT_FAINT)
              .fontFeature('"tnum" 1')
              .maxLines(1)
              .width('100%')
          }
        }
        .layoutWeight(1)
        .alignItems(HorizontalAlign.Start)
      }
      .width('100%')
      .alignItems(VerticalAlign.Top)

      if (it.matches.length > 0) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          ForEach(it.matches.slice(0, 3), (m: RadarShelfMatch, idx: number) => {
            if (formatMatchLabel(m).length > 0) {
              Text(formatMatchLabel(m))
                .fontSize(10)
                .fontColor(Theme.TEXT_DIM)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .padding({ left: 7, right: 7, top: 3, bottom: 3 })
                .backgroundColor(Theme.BG_RAISED)
                .border({ width: 0.5, color: Theme.STROKE })
                .borderRadius(Theme.R_PILL)
                .margin({ right: 5, bottom: 4 })
            }
          }, (m: RadarShelfMatch, idx: number) => `sm-${it.number}-${idx}-${m.kind}-${m.target_value}`)
        }
        .width('100%')
      }

      Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.End, alignItems: ItemAlign.Center }) {
        Text('复制番号')
          .fontSize(11)
          .fontColor(Theme.TEXT_DIM)
          .maxLines(1)
          .padding({ left: 10, right: 10, top: 5, bottom: 5 })
          .backgroundColor(Theme.STROKE)
          .border({ width: 0.6, color: Theme.STROKE_HI })
          .borderRadius(Theme.R_PILL)
          .margin({ left: 6, top: 2 })
          .onClick(() => { this.copyNumber(it.number); })

        if (it.item_id > 0) {
          Text('查看片库')
            .fontSize(11)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ON_ACCENT)
            .maxLines(1)
            .padding({ left: 11, right: 11, top: 5, bottom: 5 })
            .backgroundColor(Theme.ACCENT)
            .borderRadius(Theme.R_PILL)
            .margin({ left: 6, top: 2 })
            .onClick(() => { this.openLibraryDetail(it.item_id); })
        }
      }
      .width('100%')
    }
    .width('100%')
    .padding(11)
    .backgroundColor(Theme.CARD)
    .borderRadius(Theme.R_CARD)
    .border({ width: 0.6, color: it.wanted ? Theme.inkAlpha(0.38) : Theme.STROKE })
    .onClick(() => { this.openDetail(it); })
  }

  @Builder
  MetaLine(label: string, value: string) {
    Row({ space: 8 }) {
      Text(label)
        .fontSize(12)
        .fontColor(Theme.TEXT_FAINT)
        .flexShrink(0)
      Text(value)
        .fontSize(12.5)
        .fontColor(Theme.TEXT)
        .layoutWeight(1)
    }
    .width('100%')
    .alignItems(VerticalAlign.Top)
  }

  @Builder
  DetailView(d: RadarShelfDetail) {
    Stack({ alignContent: Alignment.Center }) {
      Column() {
        // 详情顶栏
        Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween, alignItems: ItemAlign.Center }) {
          Row({ space: 8 }) {
            Row() {
              Text('‹')
                .fontSize(18)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.TEXT)
            }
            .constraintSize({ minWidth: 34, minHeight: 34 })
            .padding({ left: 10, right: 10, top: 4, bottom: 4 })
            .justifyContent(FlexAlign.Center)
            .alignItems(VerticalAlign.Center)
            .backgroundColor(Theme.STROKE)
            .border({ width: 0.6, color: Theme.STROKE_HI })
            .borderRadius(Theme.R_PILL)
            .onClick(() => { this.closeDetail(); })

            Text(d.number)
              .fontSize(16)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
              .fontFeature('"tnum" 1')
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .constraintSize({ maxWidth: '68%' })
          }
          .alignItems(VerticalAlign.Center)
          .margin({ top: 2, bottom: 2 })

          Text('复制番号')
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .maxLines(1)
            .padding({ left: 10, right: 10, top: 6, bottom: 6 })
            .backgroundColor(Theme.STROKE)
            .border({ width: 0.6, color: Theme.STROKE_HI })
            .borderRadius(Theme.R_PILL)
            .margin({ top: 2, bottom: 2 })
            .onClick(() => { this.copyNumber(d.number); })
        }
        .width('100%')
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: this.topInset + 8, bottom: 8 })

        if (this.detailForbidden) {
          this.StateView('无权查看该作品详情', '当前账号暂无查看此条完整资料的权限', '返回列表', 'close_detail')
        } else {
          Scroll() {
            Column({ space: 12 }) {
              if (this.resolveImageSrc(d.cover).length > 0) {
                Image(this.resolveImageSrc(d.cover))
                  .width('100%')
                  .aspectRatio(1.48)
                  .objectFit(ImageFit.Cover)
                  .borderRadius(Theme.R_CARD)
                  .backgroundColor(Theme.BG_RAISED)
                  .onError(() => { this.onImageLoadError(d.cover); })
              }

              Column({ space: 6 }) {
                Text(d.title.length > 0 ? d.title : d.number)
                  .fontSize(16)
                  .fontWeight(FontWeight.Bold)
                  .fontColor(Theme.TEXT)
                  .width('100%')

                if (d.original_title.length > 0 && d.original_title !== d.title) {
                  Text(d.original_title)
                    .fontSize(12)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')
                }

                Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                  Text(d.number)
                    .fontSize(11)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ACCENT_INK)
                    .fontFeature('"tnum" 1')
                    .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                    .backgroundColor(Theme.accentAlpha(0.16))
                    .borderRadius(Theme.R_PILL)
                    .margin({ right: 6, top: 4 })
                    .onClick(() => { this.copyNumber(d.number); })

                  if (d.release_date.length > 0) {
                    Text(d.release_date)
                      .fontSize(11)
                      .fontColor(Theme.TEXT_DIM)
                      .fontFeature('"tnum" 1')
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor(Theme.STROKE)
                      .borderRadius(Theme.R_PILL)
                      .margin({ right: 6, top: 4 })
                  }

                  if (formatRuntime(d.runtime_sec).length > 0) {
                    Text(formatRuntime(d.runtime_sec))
                      .fontSize(11)
                      .fontColor(Theme.TEXT_DIM)
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor(Theme.STROKE)
                      .borderRadius(Theme.R_PILL)
                      .margin({ right: 6, top: 4 })
                  }

                  if (d.owned) {
                    Text('已有片源（含离线）')
                      .fontSize(11)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor(Theme.accentAlpha(0.16))
                      .borderRadius(Theme.R_PILL)
                      .margin({ right: 6, top: 4 })
                  } else if (d.folded) {
                    Text('合集')
                      .fontSize(11)
                      .fontColor(Theme.GOLD)
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.16))
                      .borderRadius(Theme.R_PILL)
                      .margin({ right: 6, top: 4 })
                  } else {
                    Text('待入库')
                      .fontSize(11)
                      .fontColor(Theme.TEXT_DIM)
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor(Theme.STROKE)
                      .borderRadius(Theme.R_PILL)
                      .margin({ right: 6, top: 4 })
                  }

                  if (d.wanted) {
                    Text('想看')
                      .fontSize(11)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor(Theme.alphaOf(Theme.ACCENT2, 0.2))
                      .borderRadius(Theme.R_PILL)
                      .margin({ right: 6, top: 4 })
                  }
                }
                .width('100%')
              }
              .width('100%')
              .alignItems(HorizontalAlign.Start)

              // 操作条（窄屏和大字自动换行）
              Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                if (d.item_id > 0) {
                  Text('查看片库详情')
                    .fontSize(12.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ON_ACCENT)
                    .maxLines(1)
                    .padding({ left: 14, right: 14, top: 9, bottom: 9 })
                    .backgroundColor(Theme.ACCENT)
                    .borderRadius(Theme.R_PILL)
                    .margin({ right: 8, bottom: 6 })
                    .onClick(() => { this.openLibraryDetail(d.item_id); })
                }

                Text('复制番号')
                  .fontSize(12.5)
                  .fontColor(Theme.TEXT)
                  .maxLines(1)
                  .padding({ left: 14, right: 14, top: 9, bottom: 9 })
                  .backgroundColor(Theme.CARD)
                  .border({ width: 0.6, color: Theme.STROKE_HI })
                  .borderRadius(Theme.R_PILL)
                  .margin({ right: 8, bottom: 6 })
                  .onClick(() => { this.copyNumber(d.number); })

                if (this.canAdminRefresh()) {
                  Row({ space: 6 }) {
                    if (this.refreshingItem) {
                      LoadingProgress().width(13).height(13).color(Theme.ACCENT_INK)
                    }
                    Text(this.refreshingItem ? '正在补资料…' : '单条补资料')
                      .fontSize(12.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                      .maxLines(1)
                  }
                  .padding({ left: 14, right: 14, top: 9, bottom: 9 })
                  .backgroundColor(Theme.accentAlpha(0.16))
                  .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                  .borderRadius(Theme.R_PILL)
                  .margin({ right: 8, bottom: 6 })
                  .onClick(() => {
                    if (!this.refreshingItem) {
                      this.confirmRefresh = true;
                    }
                  })
                }
              }
              .width('100%')

              if (this.detailLoading) {
                Row({ space: 8 }) {
                  LoadingProgress().width(14).height(14).color(Theme.ACCENT)
                  Text('正在读取完整资料…')
                    .fontSize(12)
                    .fontColor(Theme.TEXT_DIM)
                }
                .width('100%')
                .padding({ left: 12, right: 12, top: 8, bottom: 8 })
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_IMG)
                .border({ width: 0.5, color: Theme.STROKE })
              }

              if (this.detailError.length > 0) {
                Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween, alignItems: ItemAlign.Center }) {
                  Text(this.detailError)
                    .fontSize(12)
                    .fontColor(Theme.GOLD)
                    .margin({ right: 8, top: 2, bottom: 2 })
                  Text('稍后重试')
                    .fontSize(11.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ACCENT_INK)
                    .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                    .backgroundColor(Theme.accentAlpha(0.18))
                    .borderRadius(Theme.R_PILL)
                    .margin({ top: 2, bottom: 2 })
                    .onClick(() => { this.fetchDetail(d.number); })
                }
                .width('100%')
                .padding({ left: 12, right: 12, top: 8, bottom: 8 })
                .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.12))
                .border({ width: 0.6, color: Theme.alphaOf(Theme.GOLD, 0.35) })
                .borderRadius(Theme.R_IMG)
              }

              if (this.refreshNotice.length > 0) {
                Text(this.refreshNotice)
                  .fontSize(12)
                  .fontColor(this.refreshNoticeTone === 'error'
                    ? Theme.DANGER
                    : (this.refreshNoticeTone === 'warn' ? Theme.GOLD : Theme.ACCENT_INK))
                  .width('100%')
                  .padding({ left: 12, right: 12, top: 8, bottom: 8 })
                  .backgroundColor(this.refreshNoticeTone === 'error'
                    ? Theme.alphaOf(Theme.DANGER, 0.14)
                    : (this.refreshNoticeTone === 'warn'
                      ? Theme.alphaOf(Theme.GOLD, 0.12)
                      : Theme.accentAlpha(0.14)))
                  .borderRadius(Theme.R_IMG)
                  .border({
                    width: 0.6,
                    color: this.refreshNoticeTone === 'error'
                      ? Theme.alphaOf(Theme.DANGER, 0.35)
                      : (this.refreshNoticeTone === 'warn'
                        ? Theme.alphaOf(Theme.GOLD, 0.35)
                        : Theme.inkAlpha(0.35))
                  })
              }

              // 追更命中原因（独立于真实演员）
              if (d.matches.length > 0) {
                Column({ space: 6 }) {
                  Text('命中原因')
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')
                  Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                    ForEach(d.matches, (m: RadarShelfMatch, idx: number) => {
                      if (formatMatchLabel(m).length > 0) {
                        Text(formatMatchLabel(m))
                          .fontSize(11.5)
                          .fontColor(Theme.TEXT)
                          .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                          .backgroundColor(Theme.BG_RAISED)
                          .border({ width: 0.6, color: Theme.STROKE })
                          .borderRadius(Theme.R_PILL)
                          .margin({ right: 6, bottom: 6 })
                      }
                    }, (m: RadarShelfMatch, idx: number) => `dm-${idx}-${m.kind}-${m.target_value}`)
                  }
                  .width('100%')
                }
                .width('100%')
                .padding(12)
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_CARD)
                .border({ width: 0.5, color: Theme.STROKE })
              }

              // 真实演员
              if (d.actors.length > 0) {
                Column({ space: 6 }) {
                  Text('演员')
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')
                  Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                    ForEach(d.actors, (actor: string, idx: number) => {
                      Text(actor)
                        .fontSize(12)
                        .fontColor(Theme.TEXT)
                        .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                        .backgroundColor(Theme.BG_RAISED)
                        .border({ width: 0.6, color: Theme.STROKE_HI })
                        .borderRadius(Theme.R_PILL)
                        .margin({ right: 6, bottom: 6 })
                    }, (actor: string, idx: number) => `da-${idx}-${actor}`)
                  }
                  .width('100%')
                }
                .width('100%')
                .padding(12)
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_CARD)
                .border({ width: 0.5, color: Theme.STROKE })
              }

              // 剧情简介
              if (d.plot.length > 0) {
                Column({ space: 6 }) {
                  Text('剧情')
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')
                  Text(d.plot)
                    .fontSize(13)
                    .fontColor(Theme.TEXT)
                    .width('100%')
                }
                .width('100%')
                .padding(12)
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_CARD)
                .border({ width: 0.5, color: Theme.STROKE })
              }

              // 制作信息（按需展示有值项）
              if (d.studio.length > 0 || d.publisher.length > 0 || d.series.length > 0 || d.director.length > 0) {
                Column({ space: 7 }) {
                  if (d.studio.length > 0) {
                    this.MetaLine('制作商', d.studio)
                  }
                  if (d.publisher.length > 0 && d.publisher !== d.studio) {
                    this.MetaLine('发行商', d.publisher)
                  }
                  if (d.series.length > 0) {
                    this.MetaLine('系列', d.series)
                  }
                  if (d.director.length > 0) {
                    this.MetaLine('导演', d.director)
                  }
                }
                .width('100%')
                .padding(12)
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_CARD)
                .border({ width: 0.5, color: Theme.STROKE })
              }

              // 标签
              if (d.tags.length > 0) {
                Column({ space: 6 }) {
                  Text('标签')
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')
                  Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                    ForEach(d.tags, (tag: string, idx: number) => {
                      Text(tag)
                        .fontSize(11.5)
                        .fontColor(Theme.TEXT_DIM)
                        .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                        .backgroundColor(Theme.STROKE)
                        .borderRadius(Theme.R_PILL)
                        .margin({ right: 6, bottom: 6 })
                    }, (tag: string, idx: number) => `dt-${idx}-${tag}`)
                  }
                  .width('100%')
                }
                .width('100%')
                .padding(12)
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_CARD)
                .border({ width: 0.5, color: Theme.STROKE })
              }

              // 剧照（失效图自动剔除，全失效则不占空）
              if (this.visibleStillsOf(d).length > 0) {
                Column({ space: 8 }) {
                  Text('剧照')
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')
                  Scroll() {
                    Row({ space: 8 }) {
                      ForEach(this.visibleStillsOf(d), (rawUrl: string, idx: number) => {
                        Image(this.resolveImageSrc(rawUrl))
                          .width(156)
                          .height(98)
                          .objectFit(ImageFit.Cover)
                          .borderRadius(Theme.R_IMG)
                          .backgroundColor(Theme.BG_RAISED)
                          .onError(() => { this.onImageLoadError(rawUrl); })
                      }, (rawUrl: string, idx: number) => `ds-${idx}-${this.imgStateTick}-${rawUrl}`)
                    }
                  }
                  .scrollable(ScrollDirection.Horizontal)
                  .scrollBar(BarState.Off)
                  .width('100%')
                }
                .width('100%')
                .padding(12)
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_CARD)
                .border({ width: 0.5, color: Theme.STROKE })
              }

              // 资料来源
              if (d.sources.length > 0) {
                Column({ space: 6 }) {
                  Text('资料来源')
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')
                  Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                    ForEach(d.sources, (src: string, idx: number) => {
                      Text(src)
                        .fontSize(11)
                        .fontColor(Theme.TEXT_DIM)
                        .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                        .backgroundColor(Theme.BG_RAISED)
                        .border({ width: 0.5, color: Theme.STROKE })
                        .borderRadius(Theme.R_PILL)
                        .margin({ right: 6, bottom: 5 })
                    }, (src: string, idx: number) => `dsrc-${idx}-${src}`)
                  }
                  .width('100%')
                }
                .width('100%')
                .padding(12)
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_CARD)
                .border({ width: 0.5, color: Theme.STROKE })
              }

              Blank().height(Theme.pageBottomSafe())
            }
            .width('100%')
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
          }
          .layoutWeight(1)
          .scrollBar(BarState.Off)
        }
      }
      .width('100%')
      .height('100%')

      // 管理员显式补资料二次确认层
      if (this.confirmRefresh && this.canAdminRefresh()) {
        Column() {
          Column({ space: 12 }) {
            Text('按番号补充资料')
              .fontSize(15)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
              .width('100%')
            Text(`将按番号「${d.number}」向已配置资料站查询并补充该条作品资料，不会修改追更订阅，也不会新建片库条目。`)
              .fontSize(12.5)
              .fontColor(Theme.TEXT_DIM)
              .width('100%')
            Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.End, alignItems: ItemAlign.Center }) {
              Text('取消')
                .fontSize(12.5)
                .fontColor(Theme.TEXT_DIM)
                .padding({ left: 14, right: 14, top: 8, bottom: 8 })
                .backgroundColor(Theme.STROKE)
                .borderRadius(Theme.R_PILL)
                .margin({ left: 8, top: 4 })
                .onClick(() => { this.confirmRefresh = false; })
              Text('确认查询')
                .fontSize(12.5)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ON_ACCENT)
                .padding({ left: 15, right: 15, top: 8, bottom: 8 })
                .backgroundColor(Theme.ACCENT)
                .borderRadius(Theme.R_PILL)
                .margin({ left: 8, top: 4 })
                .onClick(() => { this.runAdminRefresh(); })
            }
            .width('100%')
          }
          .width('90%')
          .constraintSize({ maxWidth: 360 })
          .padding(16)
          .backgroundColor(Theme.BG_RAISED)
          .borderRadius(Theme.R_CARD)
          .border({ width: 0.75, color: Theme.STROKE_HI })
          .onClick(() => {})
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.Center)
        .alignItems(HorizontalAlign.Center)
        .backgroundColor(Theme.alphaOf(Theme.BG, 0.78))
        .onClick(() => { this.confirmRefresh = false; })
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }

  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      if (this.activeNumber.length > 0 && this.activeDetail !== undefined) {
        this.DetailView(this.activeDetail)
      } else {
        Column() {
          // 列表顶栏
          Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween, alignItems: ItemAlign.Center }) {
            Row({ space: 8 }) {
              Row() {
                Text('‹')
                  .fontSize(18)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
              }
              .constraintSize({ minWidth: 34, minHeight: 34 })
              .padding({ left: 10, right: 10, top: 4, bottom: 4 })
              .justifyContent(FlexAlign.Center)
              .alignItems(VerticalAlign.Center)
              .backgroundColor(Theme.STROKE)
              .border({ width: 0.6, color: Theme.STROKE_HI })
              .borderRadius(Theme.R_PILL)
              .onClick(() => { this.onClose(); })

              Text('订阅资料')
                .fontSize(18)
                .fontWeight(FontWeight.Bold)
                .fontColor(Theme.TEXT)
                .maxLines(1)
            }
            .alignItems(VerticalAlign.Center)
            .margin({ top: 2, bottom: 2 })

            if (this.viewMode === 'ready') {
              Row({ space: 5 }) {
                if (this.refreshingList) {
                  LoadingProgress().width(12).height(12).color(Theme.ACCENT_INK)
                }
                Text(this.refreshingList ? '刷新中…' : '刷新')
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_DIM)
                  .maxLines(1)
              }
              .padding({ left: 10, right: 10, top: 6, bottom: 6 })
              .backgroundColor(Theme.STROKE)
              .border({ width: 0.6, color: Theme.STROKE_HI })
              .borderRadius(Theme.R_PILL)
              .margin({ top: 2, bottom: 2 })
              .onClick(() => {
                if (!this.loading && !this.refreshingList) {
                  this.loadList(false, true);
                }
              })
            }
          }
          .width('100%')
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: this.topInset + 8, bottom: 6 })

          if (this.viewMode === 'demo') {
            this.StateView('演示模式不展示订阅资料', '请连接个人服务并登录账号后查看订阅作品资料', '返回追更雷达', 'close')
          } else if (this.viewMode === 'unauth') {
            this.StateView('请先登录账号', '登录后可浏览个人订阅作品资料，当前未加载任何账号数据', '返回追更雷达', 'close')
          } else if (this.viewMode === 'forbidden') {
            this.StateView('暂无访问权限', '当前账号无权查看订阅资料，如有需要请联系管理员', '稍后重试', 'retry_list')
          } else {
            // 搜索框
            Row({ space: 6 }) {
              TextInput({ text: this.queryInput, placeholder: '搜番号、片名、演员或制作商' })
                .layoutWeight(1)
                .constraintSize({ minHeight: 36 })
                .fontSize(13)
                .fontColor(Theme.TEXT)
                .placeholderColor(Theme.TEXT_FAINT)
                .placeholderFont({ size: 12.5 })
                .caretColor(Theme.ACCENT)
                .maxLength(SHELF_QUERY_MAX)
                .enterKeyType(EnterKeyType.Search)
                .backgroundColor(Theme.CARD)
                .border({ width: 0.6, color: Theme.STROKE })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 12, right: 12, top: 8, bottom: 8 })
                .onChange((val: string) => { this.onQueryChanged(val); })
                .onSubmit((_key: EnterKeyType) => { this.submitSearch(); })

              if (this.queryInput.length > 0) {
                Text('✕')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                  .padding({ left: 9, right: 9, top: 8, bottom: 8 })
                  .backgroundColor(Theme.STROKE)
                  .borderRadius(Theme.R_PILL)
                  .flexShrink(0)
                  .onClick(() => { this.clearSearch(); })
              }

              Text('搜索')
                .fontSize(12)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ACCENT_INK)
                .padding({ left: 11, right: 11, top: 8, bottom: 8 })
                .backgroundColor(Theme.accentAlpha(0.16))
                .border({ width: 0.6, color: Theme.inkAlpha(0.35) })
                .borderRadius(Theme.R_PILL)
                .flexShrink(0)
                .onClick(() => { this.submitSearch(); })
            }
            .width('100%')
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })

            // 分组切换（横滑防 320 窄屏与大字挤压）
            Scroll() {
              Row({ space: 7 }) {
                ForEach(SHELF_SECTIONS, (opt: ShelfSectionOpt) => {
                  Text(this.countsLoaded && this.countForSection(opt.key) > 0
                    ? `${opt.label} ${this.countForSection(opt.key)}`
                    : opt.label)
                    .fontSize(12)
                    .fontWeight(this.section === opt.key ? FontWeight.Medium : FontWeight.Normal)
                    .fontColor(this.section === opt.key ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                    .maxLines(1)
                    .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                    .backgroundColor(this.section === opt.key ? Theme.accentAlpha(0.18) : Theme.STROKE)
                    .border({
                      width: 0.6,
                      color: this.section === opt.key ? Theme.inkAlpha(0.4) : Theme.STROKE
                    })
                    .borderRadius(Theme.R_PILL)
                    .onClick(() => { this.selectSection(opt.key); })
                }, (opt: ShelfSectionOpt) => `ssec-${opt.key}-${this.section}-${this.countsLoaded ? this.countForSection(opt.key) : -1}-${this.themeEpoch}`)
              }
              .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
            }
            .scrollable(ScrollDirection.Horizontal)
            .scrollBar(BarState.Off)
            .width('100%')

            // 已有列表时手动刷新失败的轻提示条（保留原列表）
            if (this.listInlineError.length > 0) {
              Column() {
                Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween, alignItems: ItemAlign.Center }) {
                  Text(this.listInlineError)
                    .fontSize(11.5)
                    .fontColor(Theme.GOLD)
                    .margin({ right: 8, top: 2, bottom: 2 })
                  Text('重试')
                    .fontSize(11)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ACCENT_INK)
                    .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                    .backgroundColor(Theme.accentAlpha(0.18))
                    .borderRadius(Theme.R_PILL)
                    .onClick(() => { this.loadList(false, true); })
                }
                .width('100%')
                .padding({ left: 12, right: 12, top: 7, bottom: 7 })
                .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.12))
                .border({ width: 0.6, color: Theme.alphaOf(Theme.GOLD, 0.35) })
                .borderRadius(Theme.R_IMG)
              }
              .width('100%')
              .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
            }

            if (this.loading) {
              Column() {
                LoadingProgress().width(28).height(28).color(Theme.ACCENT)
              }
              .width('100%')
              .layoutWeight(1)
              .justifyContent(FlexAlign.Center)
            } else if (this.viewMode === 'error') {
              this.StateView('暂时无法获取订阅资料', '服务暂不可用或网络异常，请稍后重试', '稍后重试', 'retry_list')
            } else if (this.items.length === 0) {
              this.StateView(
                this.emptyListTitle(),
                this.emptyListSub(),
                this.appliedQuery.length > 0 ? '清空搜索' : '',
                this.appliedQuery.length > 0 ? 'clear_search' : ''
              )
            } else {
              Scroll() {
                Column({ space: 10 }) {
                  Row() {
                    Text(this.appliedQuery.length > 0
                      ? `${this.sectionLabelOf(this.section)} · 匹配 ${this.total > 0 ? this.total : this.items.length} 部`
                      : `${this.sectionLabelOf(this.section)} · 共 ${this.total > 0 ? this.total : this.items.length} 部`)
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                      .maxLines(1)
                      .textOverflow({ overflow: TextOverflow.Ellipsis })
                  }
                  .width('100%')
                  .padding({ left: 2, right: 2 })

                  ForEach(this.items, (it: RadarShelfItem) => {
                    this.ShelfCard(it)
                  }, (it: RadarShelfItem) => `si-${it.number}-${it.item_id}-${it.owned ? 1 : 0}-${it.wanted ? 1 : 0}-${it.enriched ? 1 : 0}-${it.title}-${it.cover}-${this.imgStateTick}-${this.themeEpoch}`)

                  if (this.loadMoreError.length > 0) {
                    Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.Center, alignItems: ItemAlign.Center }) {
                      Text(this.loadMoreError)
                        .fontSize(12)
                        .fontColor(Theme.GOLD)
                        .margin({ right: 8, top: 4, bottom: 4 })
                      Text('重试加载')
                        .fontSize(12)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.ACCENT_INK)
                        .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                        .backgroundColor(Theme.accentAlpha(0.18))
                        .borderRadius(Theme.R_PILL)
                        .onClick(() => { this.loadList(true, true); })
                    }
                    .width('100%')
                    .padding({ top: 6, bottom: 6 })
                  } else if (this.hasMore) {
                    Row({ space: 6 }) {
                      if (this.loadingMore) {
                        LoadingProgress().width(14).height(14).color(Theme.ACCENT_INK)
                      }
                      Text(this.loadingMore ? '正在加载更多…' : `加载更多（已显示 ${this.items.length}/${this.total > 0 ? this.total : this.items.length}）`)
                        .fontSize(12)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.ACCENT_INK)
                    }
                    .width('100%')
                    .justifyContent(FlexAlign.Center)
                    .padding({ top: 10, bottom: 10 })
                    .backgroundColor(Theme.CARD)
                    .border({ width: 0.6, color: Theme.STROKE_HI })
                    .borderRadius(Theme.R_CARD)
                    .onClick(() => { this.loadList(true, true); })
                  } else if (this.items.length > 0) {
                    Text(`已显示全部 ${this.items.length} 部`)
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                      .width('100%')
                      .textAlign(TextAlign.Center)
                      .padding({ top: 4, bottom: 4 })
                  }

                  Blank().height(Theme.pageBottomSafe())
                }
                .width('100%')
                .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
              }
              .layoutWeight(1)
              .scrollBar(BarState.Off)
            }
          }
        }
        .width('100%')
        .height('100%')
      }

      if (this.toast.length > 0) {
        Text(this.toast)
          .fontSize(12)
          .fontColor(Theme.TEXT)
          .padding({ left: 16, right: 16, top: 9, bottom: 9 })
          .backgroundColor(Theme.alphaOf(Theme.BG_RAISED, 0.94))
          .border({ width: 0.6, color: Theme.STROKE_HI })
          .borderRadius(Theme.R_PILL)
          .margin({ bottom: Theme.pageBottomSafe() + 8 })
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
    .onClick(() => {})
  }
}
