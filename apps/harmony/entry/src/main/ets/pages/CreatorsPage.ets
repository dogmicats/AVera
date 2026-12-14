import { router } from '@kit.ArkUI';
import { httpGet, httpPost, HttpError } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { DetailParams } from '../common/Types';

interface LibCreator { id: number; name: string; creator_kind: string; item_count: number; platform: string; previews: string[]; }
interface CreatorWork { id: number; canonical_key: string; number: string; title: string; }
interface DiscoverCreator { key: string; canonical_name: string; display_name: string; platform: string; previews: string[]; aliases: string[]; handles: string[]; kind: string; subscribed: boolean; owned_count: number; trend_badge: string; bio: string; }
interface SniffItem { uri: string; title: string; label: string; size_text: string; source: string; }
interface SniffLibBody { limit: number; }
interface SubLibBody { subscribed: boolean; }
interface SniffDiscBody { name: string; limit: number; }
interface SubDiscBody { canonical_name: string; display_name: string; kind: string; platform: string; subscribed: boolean; }
interface ClueBody { title: string; uri: string; }

function cleanText(raw: Object | undefined | null): string {
  if (typeof raw !== 'string') { return ''; }
  return (raw as string).replace(/https?:\/\/\S+/gi, '外部来源').replace(/magnet:\S+/gi, '磁力线索').replace(/ed2k:\S+/gi, '电驴线索').replace(/[a-z0-9._%+-]+:[^@\s]+@/gi, '').trim();
}
function safeInt(raw: Object | undefined | null): number {
  if (typeof raw === 'number' && isFinite(raw)) { return Math.trunc(raw); }
  if (typeof raw === 'string') { const n: number = Number(raw); return isFinite(n) ? Math.trunc(n) : 0; }
  return 0;
}
function strList(raw: Object | undefined | null, clean: boolean): string[] {
  if (!Array.isArray(raw)) { return []; }
  const src: Object[] = raw as Object[];
  const out: string[] = [];
  for (let i: number = 0; i < src.length; i++) {
    if (typeof src[i] !== 'string') { continue; }
    const v: string = clean ? cleanText(src[i]) : (src[i] as string).trim();
    if (v.length > 0 && out.indexOf(v) < 0) { out.push(v); }
  }
  return out;
}
function originOf(url: string): string {
  const s: string = url.trim().toLowerCase();
  const idx: number = s.indexOf('://');
  if (idx <= 0) { return ''; }
  const scheme: string = s.substring(0, idx);
  if (scheme !== 'http' && scheme !== 'https') { return ''; }
  const rest: string = s.substring(idx + 3);
  let end: number = rest.length;
  const cuts: number[] = [rest.indexOf('/'), rest.indexOf('?'), rest.indexOf('#')];
  for (let i: number = 0; i < cuts.length; i++) { if (cuts[i] >= 0 && cuts[i] < end) { end = cuts[i]; } }
  const host: string = rest.substring(0, end);
  return host.length > 0 ? `${scheme}://${host}` : '';
}
function safeMediaUrl(raw: string): string {
  const s: string = raw.trim();
  if (s.length === 0 || s.startsWith('//') || s.indexOf('\\') >= 0) { return ''; }
  if (s.startsWith('/api/')) { return Store.I.user.length > 0 ? Store.I.img(s) : ''; }
  const target: string = originOf(s);
  if (target.length === 0 || !s.substring(target.length).startsWith('/api/')) { return ''; }
  const bases: string[] = [Store.I.user, Store.I.amane, Store.I.lanUser, Store.I.lanAmane, Store.I.wanUser, Store.I.wanAmane];
  for (let i: number = 0; i < bases.length; i++) { if (originOf(bases[i]) === target) { return Store.I.img(s); } }
  return '';
}
function collectPreviews(imgs: Object | undefined, posters: Object | undefined, avatar: Object | undefined): string[] {
  const raw: string[] = strList(imgs, false).concat(strList(posters, false));
  if (typeof avatar === 'string' && (avatar as string).trim().length > 0) { raw.push((avatar as string).trim()); }
  const out: string[] = [];
  for (let i: number = 0; i < raw.length; i++) {
    const u: string = safeMediaUrl(raw[i]);
    if (u.length > 0 && out.indexOf(u) < 0) { out.push(u); }
  }
  return out;
}
function jsonArray(rawText: string, key: string): Object[] {
  const obj: Record<string, Object> = JSON.parse(rawText) as Record<string, Object>;
  return Array.isArray(obj[key]) ? (obj[key] as Object[]) : [];
}
function parseLibCreators(rawText: string): LibCreator[] {
  const list: Object[] = jsonArray(rawText, 'items');
  const out: LibCreator[] = [];
  for (let i: number = 0; i < list.length; i++) {
    const it = list[i] as Record<string, Object>;
    const id: number = it !== undefined && it !== null ? Math.max(0, safeInt(it['id'])) : 0;
    if (id <= 0) { continue; }
    const name: string = cleanText(it['name']);
    out.push({ id: id, name: name.length > 0 ? name : `创作者 #${id}`, creator_kind: cleanText(it['creator_kind']), item_count: Math.max(0, safeInt(it['item_count'])), platform: cleanText(it['platform']), previews: collectPreviews(it['preview_images'], it['preview_posters'], it['avatar_url']) });
  }
  return out;
}
function parseWorks(rawText: string): CreatorWork[] {
  const list: Object[] = jsonArray(rawText, 'works');
  const out: CreatorWork[] = [];
  for (let i: number = 0; i < list.length; i++) {
    const w = list[i] as Record<string, Object>;
    if (w === undefined || w === null) { continue; }
    const num: string = cleanText(w['number']); const title: string = cleanText(w['title']);
    out.push({ id: Math.max(0, safeInt(w['id'])), canonical_key: typeof w['canonical_key'] === 'string' ? (w['canonical_key'] as string).trim() : '', number: num, title: title.length > 0 ? title : (num.length > 0 ? num : '未命名作品') });
  }
  return out;
}
function parseDiscover(rawText: string): DiscoverCreator[] {
  const list: Object[] = jsonArray(rawText, 'items');
  const out: DiscoverCreator[] = [];
  for (let i: number = 0; i < list.length; i++) {
    const it = list[i] as Record<string, Object>;
    if (it === undefined || it === null || safeInt(it['owned_count']) > 0) { continue; }
    const cname: string = cleanText(it['canonical_name']); const dname: string = cleanText(it['display_name']);
    const name: string = dname.length > 0 ? dname : cname;
    if (name.length === 0) { continue; }
    out.push({ key: cname.length > 0 ? cname : name, canonical_name: cname.length > 0 ? cname : name, display_name: name, platform: cleanText(it['platform']), previews: collectPreviews(it['preview_images'], undefined, it['avatar_url']), aliases: strList(it['aliases'], true), handles: strList(it['handles'], true), kind: cleanText(it['kind']), subscribed: Boolean(it['subscribed']), owned_count: 0, trend_badge: cleanText(it['trend_badge']), bio: cleanText(it['bio']) });
  }
  return out;
}
function parseSniff(rawText: string): SniffItem[] {
  const list: Object[] = jsonArray(rawText, 'items');
  const out: SniffItem[] = [];
  for (let i: number = 0; i < list.length; i++) {
    const it = list[i] as Record<string, Object>;
    if (it === undefined || it === null) { continue; }
    const title: string = cleanText(it['title']); const label: string = cleanText(it['label']);
    out.push({ uri: typeof it['uri'] === 'string' ? (it['uri'] as string).trim() : '', title: title.length > 0 ? title : (label.length > 0 ? label : '未命名资源'), label: label, size_text: cleanText(it['size_text']), source: cleanText(it['source']) });
  }
  return out;
}
function safeError(err: Object, fallback: string): string {
  if (err instanceof HttpError) {
    if (err.code === 401) { return '登录状态已失效，请重新登录后再试。'; }
    if (err.code === 403) { return '当前账号暂无该操作权限。'; }
    if (err.code === 404) { return '当前服务端暂未开启该接口。'; }
    if (err.code === 408 || err.code === 504) { return '请求超时，请稍后重试。'; }
    if (err.code === 429) { return '操作过于频繁，请稍后再试。'; }
    if (err.code >= 500) { return '服务暂时繁忙，请稍后重试。'; }
  }
  return fallback;
}

@Component
struct CreatorCollageStage {
  @Prop @Watch('onUrlsChange') urls: string[] = [];
  @Prop title: string = '';
  @Prop subline: string = '';
  @Prop badge: string = '';
  @Prop subBadge: string = '';
  @State private visible: string[] = [];
  private failed: string[] = [];
  private lastKey: string = '';

  aboutToAppear(): void { this.lastKey = this.urls.join('\n'); this.failed = []; this.recompute(); }
  private onUrlsChange(): void {
    const key: string = this.urls.join('\n');
    if (key !== this.lastKey) { this.lastKey = key; this.failed = []; this.recompute(); }
  }
  private recompute(): void {
    const out: string[] = [];
    for (let i: number = 0; i < this.urls.length && out.length < 3; i++) {
      const u: string = this.urls[i];
      if (u.length > 0 && this.failed.indexOf(u) < 0) { out.push(u); }
    }
    this.visible = out;
  }
  private markFailed(u: string): void {
    if (u.length === 0 || this.failed.indexOf(u) >= 0) { return; }
    this.failed.push(u);
    this.recompute();
  }
  private initialChar(): string { const t: string = this.title.trim(); return t.length > 0 ? t.substring(0, 1).toUpperCase() : '?'; }

  @Builder
  TileImg(url: string) {
    Image(url).width('100%').height('100%').objectFit(ImageFit.Cover)
      .onComplete((ev) => { if (ev !== undefined && ev !== null && ev.loadingStatus === 1 && ev.width <= 0) { this.markFailed(url); } })
      .onError(() => { this.markFailed(url); })
  }

  build() {
    Stack({ alignContent: Alignment.BottomStart }) {
      if (this.visible.length >= 3) {
        Row({ space: 2 }) {
          Column() { this.TileImg(this.visible[0]) }.layoutWeight(7).height('100%').clip(true)
          Column({ space: 2 }) {
            Column() { this.TileImg(this.visible[1]) }.width('100%').layoutWeight(1).clip(true)
            Column() { this.TileImg(this.visible[2]) }.width('100%').layoutWeight(1).clip(true)
          }.layoutWeight(5).height('100%')
        }.width('100%').height('100%')
      } else if (this.visible.length === 2) {
        Row({ space: 2 }) {
          Column() { this.TileImg(this.visible[0]) }.layoutWeight(1).height('100%').clip(true)
          Column() { this.TileImg(this.visible[1]) }.layoutWeight(1).height('100%').clip(true)
        }.width('100%').height('100%')
      } else if (this.visible.length === 1) {
        this.TileImg(this.visible[0])
      } else {
        Column({ space: 5 }) {
          Text(this.initialChar()).fontSize(26).fontWeight(FontWeight.Bold).fontColor(Theme.ACCENT_INK)
          Text('暂无预览').fontSize(11).fontColor(Theme.TEXT_FAINT)
        }.width('100%').height('100%').padding({ bottom: 26 }).justifyContent(FlexAlign.Center).alignItems(HorizontalAlign.Center)
          .linearGradient({ angle: 135, colors: [[Theme.accentAlpha(0.18), 0.0], [Theme.CARD_HI, 0.72], [Theme.CARD, 1.0]] })
      }
      Column().width('100%').height('100%').hitTestBehavior(HitTestMode.None).linearGradient({
        angle: 180, colors: [[Theme.alphaOf(Theme.BG, 0.0), 0.32], [Theme.alphaOf(Theme.BG, 0.52), 0.70], [Theme.alphaOf(Theme.BG, 0.90), 1.0]]
      })
      if (this.badge.length > 0 || this.subBadge.length > 0) {
        Row({ space: 6 }) {
          if (this.badge.length > 0) {
            Text(this.badge).fontSize(10.5).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
              .padding({ left: 8, right: 8, top: 3, bottom: 3 }).backgroundColor(Theme.alphaOf(Theme.BG, 0.72))
              .border({ width: 0.6, color: Theme.STROKE_HI }).borderRadius(Theme.R_PILL)
          }
          if (this.subBadge.length > 0) {
            Text(this.subBadge).fontSize(10.5).fontWeight(FontWeight.Medium).fontColor(Theme.ACCENT_INK)
              .padding({ left: 8, right: 8, top: 3, bottom: 3 }).backgroundColor(Theme.accentAlpha(0.24))
              .border({ width: 0.6, color: Theme.inkAlpha(0.45) }).borderRadius(Theme.R_PILL)
          }
        }.width('100%').height('100%').padding(10).alignItems(VerticalAlign.Top).hitTestBehavior(HitTestMode.None)
      }
      Column({ space: 2 }) {
        Text(this.title).fontSize(15).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
        if (this.subline.length > 0) { Text(this.subline).fontSize(11).fontColor(Theme.TEXT_DIM).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }) }
      }.width('100%').padding({ left: 12, right: 12, bottom: 10 }).alignItems(HorizontalAlign.Start).hitTestBehavior(HitTestMode.None)
    }.width('100%').aspectRatio(1.6).backgroundColor(Theme.CARD_HI).clip(true)
  }
}

@Entry
@Component
struct CreatorsPage {
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaUserName') @Watch('onAccountChange') userName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountChange') userRole: string = '';
  @StorageProp('averaIsAdmin') @Watch('onAccountChange') storageAdmin: boolean = false;
  @State activeTab: string = 'library';
  @State loggedOut: boolean = false;
  @State isAdmin: boolean = false;
  @State libItems: LibCreator[] = [];
  @State libLoading: boolean = false;
  @State libError: string = '';
  @State libLoaded: boolean = false;
  @State libTotal: number = 0;
  @State discTotal: number = 0;
  @State libOffset: number = 0;
  @State discOffset: number = 0;
  @State refreshed: number = 0;
  @State subscribedIds: number[] = [];
  @State expandedLibId: number = -1;
  @State worksList: CreatorWork[] = [];
  @State worksLoading: boolean = false;
  @State worksError: string = '';
  @State discItems: DiscoverCreator[] = [];
  @State subscribedDiscKeys: string[] = [];
  @State discLoading: boolean = false;
  @State discError: string = '';
  @State discLoaded: boolean = false;
  @State expandedDiscKey: string = '';
  @State busyKey: string = '';
  @State feedbackText: string = '';
  @State sniffOpen: boolean = false;
  @State sniffTitle: string = '';
  @State sniffLoading: boolean = false;
  @State sniffError: string = '';
  @State sniffNote: string = '';
  @State sniffItems: SniffItem[] = [];
  @State clueBusyUris: string[] = [];
  @State clueDoneUris: string[] = [];

  private alive: boolean = true;
  private epoch: number = 0;
  private tabEpoch: number = 0;
  private libSeq: number = 0;
  private discSeq: number = 0;
  private worksSeq: number = 0;
  private sniffSeq: number = 0;
  private adminSeq: number = 0;
  private boundSession: AccountSession = Store.I.captureSession();

  aboutToAppear(): void { this.alive = true; this.resetForSession(); }
  onPageShow(): void { if (!Store.I.isSessionCurrent(this.boundSession) || !this.hasSession()) { this.resetForSession(); } }
  aboutToDisappear(): void { this.alive = false; this.epoch++; }
  private hasSession(): boolean { return Store.I.ready && Store.I.user.length > 0 && Store.I.token.trim().length > 0; }
  private onAccountChange(): void { if (this.alive && (!Store.I.isSessionCurrent(this.boundSession) || !this.hasSession())) { this.resetForSession(); } }
  private reqAlive(e: number, s: AccountSession): boolean { return this.alive && e === this.epoch && Store.I.isSessionCurrent(s) && this.hasSession(); }

  private resetForSession(): void {
    this.epoch++; this.tabEpoch++; this.boundSession = Store.I.captureSession();
    this.libTotal = 0; this.discTotal = 0; this.libOffset = 0; this.discOffset = 0;
    this.isAdmin = false; this.libItems = []; this.libLoading = false; this.libError = ''; this.libLoaded = false;
    this.subscribedIds = []; this.expandedLibId = -1; this.worksList = []; this.worksLoading = false; this.worksError = '';
    this.discItems = []; this.subscribedDiscKeys = []; this.discLoading = false; this.discError = ''; this.discLoaded = false;
    this.expandedDiscKey = ''; this.busyKey = ''; this.feedbackText = ''; this.closeSniff();
    if (!this.hasSession()) { this.loggedOut = true; return; }
    this.loggedOut = false;
    this.confirmAdmin();
    this.loadTab(this.activeTab);
  }
  private switchTab(next: string): void {
    if (this.activeTab === next) { return; }
    this.activeTab = next; this.tabEpoch++; this.feedbackText = ''; this.closeSniff();
    this.libLoading = false; this.discLoading = false; this.worksLoading = false;
    if ((next === 'library' && !this.libLoaded) || (next === 'discover' && !this.discLoaded)) { this.loadTab(next); }
  }
  private closeSniff(): void {
    this.sniffSeq++; this.sniffOpen = false; this.sniffTitle = ''; this.sniffLoading = false;
    this.sniffError = ''; this.sniffNote = ''; this.sniffItems = []; this.clueBusyUris = []; this.clueDoneUris = [];
  }
  private async confirmAdmin(): Promise<void> {
    const e: number = this.epoch; const s: AccountSession = this.boundSession; const seq: number = ++this.adminSeq;
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/auth/me`, Store.I.token);
      if (!this.reqAlive(e, s) || seq !== this.adminSeq) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const role: string = typeof obj['role'] === 'string' ? (obj['role'] as string).trim().toLowerCase() : '';
      this.isAdmin = role === 'admin';
      if (this.isAdmin) { this.loadSubscriptions(); }
    } catch (_err) { if (this.reqAlive(e, s) && seq === this.adminSeq) { this.isAdmin = false; } }
  }
  private async loadSubscriptions(): Promise<void> {
    const e: number = this.epoch; const s: AccountSession = this.boundSession;
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/creators/subscriptions`, Store.I.token);
      if (!this.reqAlive(e, s) || !this.isAdmin) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const ids: number[] = [];
      if (Array.isArray(obj['creator_ids'])) {
        const arr: Object[] = obj['creator_ids'] as Object[];
        for (let i: number = 0; i < arr.length; i++) { const n: number = safeInt(arr[i]); if (n > 0 && ids.indexOf(n) < 0) { ids.push(n); } }
      }
      this.subscribedIds = ids;
    } catch (_err) {}
  }
  private async loadTab(tab: string, append: boolean = false): Promise<void> {
    if (!this.hasSession()) { return; }
    const e: number = this.epoch; const t: number = this.tabEpoch; const s: AccountSession = this.boundSession;
    const isLib: boolean = tab === 'library';
    const seq: number = isLib ? ++this.libSeq : ++this.discSeq;
    if (isLib) { this.libLoading = true; this.libError = ''; } else { this.discLoading = true; this.discError = ''; }
    const offset: number = append ? (isLib ? this.libOffset : this.discOffset) : 0;
    const path: string = (isLib ? '/api/v1/creators?limit=48' : '/api/v1/creators/discover?scope=unowned&limit=36') + `&offset=${offset}`;
    try {
      const raw: string = await httpGet(`${Store.I.user}${path}`, Store.I.token);
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== (isLib ? this.libSeq : this.discSeq)) { return; }
      const payload = JSON.parse(raw) as Record<string, Object>;
      const count: number = Array.isArray(payload['items']) ? (payload['items'] as Object[]).length : 0;
      const total: number = count === 0 ? offset : Math.max(offset + count, safeInt(payload['total']));
      if (!append) { this.refreshed++; }
      this.feedbackText = '';
      if (isLib) {
        const page: LibCreator[] = parseLibCreators(raw);
        const listed: Set<number> = new Set(this.libItems.map((c: LibCreator) => c.id));
        this.libItems = append ? this.libItems.concat(page.filter((c: LibCreator) => !listed.has(c.id))) : page;
        this.libTotal = total; this.libOffset = offset + count; this.libLoaded = true;
      } else {
        const page: DiscoverCreator[] = parseDiscover(raw);
        const listed: Set<string> = new Set(this.discItems.map((c: DiscoverCreator) => c.key));
        this.discItems = append ? this.discItems.concat(page.filter((c: DiscoverCreator) => !listed.has(c.key))) : page;
        const subs: string[] = append ? this.subscribedDiscKeys.slice() : [];
        for (let i: number = 0; i < page.length; i++) {
          if (page[i].subscribed && subs.indexOf(page[i].key) < 0) { subs.push(page[i].key); }
        }
        this.subscribedDiscKeys = subs;
        this.discTotal = total; this.discOffset = offset + count; this.discLoaded = true;
      }
    } catch (err) {
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== (isLib ? this.libSeq : this.discSeq)) { return; }
      const msg: string = safeError(err as Object, isLib ? '片库创作者加载失败，请稍后重试。' : '站外热榜加载失败，请稍后重试。');
      if (isLib) { this.libError = msg; if (this.libItems.length > 0) { this.feedbackText = msg; } }
      else { this.discError = msg; if (this.discItems.length > 0) { this.feedbackText = msg; } }
    } finally {
      if (this.reqAlive(e, s) && t === this.tabEpoch && seq === (isLib ? this.libSeq : this.discSeq)) {
        if (isLib) { this.libLoading = false; } else { this.discLoading = false; }
      }
    }
  }
  private async toggleLibExpand(item: LibCreator): Promise<void> {
    if (this.expandedLibId === item.id) {
      this.expandedLibId = -1; this.worksList = []; this.worksError = ''; this.worksLoading = false; this.worksSeq++; return;
    }
    const e: number = this.epoch; const t: number = this.tabEpoch; const s: AccountSession = this.boundSession; const seq: number = ++this.worksSeq;
    this.expandedLibId = item.id; this.worksList = []; this.worksError = ''; this.worksLoading = true;
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/creators/${item.id}`, Store.I.token);
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== this.worksSeq) { return; }
      this.worksList = parseWorks(raw);
    } catch (err) {
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== this.worksSeq) { return; }
      this.worksError = safeError(err as Object, '作品列表加载失败，请稍后重试。');
    } finally {
      if (this.reqAlive(e, s) && t === this.tabEpoch && seq === this.worksSeq) { this.worksLoading = false; }
    }
  }
  private openWork(work: CreatorWork): void {
    if (work.id <= 0) { return; }
    const params: DetailParams = { id: work.id };
    router.pushUrl({ url: 'pages/DetailPage', params: params });
  }
  private isLibSub(id: number): boolean { return this.isAdmin && this.subscribedIds.indexOf(id) >= 0; }
  private isDiscSub(key: string): boolean { return this.isAdmin && this.subscribedDiscKeys.indexOf(key) >= 0; }
  private async postSub(key: string, path: string, bodyJson: string, nextSub: boolean, label: string, apply: (ok: boolean) => void): Promise<void> {
    if (!this.isAdmin || !this.hasSession() || this.busyKey.length > 0) { return; }
    const e: number = this.epoch; const s: AccountSession = this.boundSession;
    this.busyKey = key;
    try {
      const raw: string = await httpPost(`${Store.I.user}${path}`, Store.I.token, bodyJson);
      if (!this.reqAlive(e, s)) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const okSub: boolean = obj['subscribed'] !== undefined ? Boolean(obj['subscribed']) : nextSub;
      apply(okSub);
      this.feedbackText = okSub ? `已追更「${label}」` : `已取消追更「${label}」`;
    } catch (err) {
      if (this.reqAlive(e, s)) { this.feedbackText = safeError(err as Object, '追更操作失败，请稍后重试。'); }
    } finally { if (this.reqAlive(e, s) && this.busyKey === key) { this.busyKey = ''; } }
  }
  private async runSniff(title: string, path: string, bodyJson: string): Promise<void> {
    if (!this.isAdmin || !this.hasSession()) { return; }
    const e: number = this.epoch; const t: number = this.tabEpoch; const s: AccountSession = this.boundSession; const seq: number = ++this.sniffSeq;
    this.sniffOpen = true; this.sniffTitle = title; this.sniffLoading = true;
    this.sniffError = ''; this.sniffNote = ''; this.sniffItems = []; this.clueBusyUris = []; this.clueDoneUris = [];
    try {
      const raw: string = await httpPost(`${Store.I.user}${path}`, Store.I.token, bodyJson, 45000);
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== this.sniffSeq) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      this.sniffItems = parseSniff(raw);
      this.sniffNote = cleanText(obj['note'] ?? obj['message']);
    } catch (err) {
      if (!this.reqAlive(e, s) || t !== this.tabEpoch || seq !== this.sniffSeq) { return; }
      this.sniffError = safeError(err as Object, '嗅探请求失败，请稍后重试。');
    } finally { if (this.reqAlive(e, s) && t === this.tabEpoch && seq === this.sniffSeq) { this.sniffLoading = false; } }
  }
  private async keepClue(item: SniffItem): Promise<void> {
    if (!this.isAdmin || item.uri.length === 0 || this.clueBusyUris.indexOf(item.uri) >= 0 || this.clueDoneUris.indexOf(item.uri) >= 0) { return; }
    const e: number = this.epoch; const s: AccountSession = this.boundSession; const seq: number = this.sniffSeq;
    this.clueBusyUris = this.clueBusyUris.concat([item.uri]);
    try {
      const body: ClueBody = { title: item.title, uri: item.uri };
      const raw: string = await httpPost(`${Store.I.user}/api/v1/pool/clues`, Store.I.token, JSON.stringify(body));
      if (!this.reqAlive(e, s) || seq !== this.sniffSeq) { return; }
      const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const msg: string = cleanText(obj['message']);
      this.clueDoneUris = this.clueDoneUris.concat([item.uri]);
      this.feedbackText = msg.length > 0 ? msg : '已保留线索';
    } catch (err) {
      if (this.reqAlive(e, s) && seq === this.sniffSeq) { this.feedbackText = safeError(err as Object, '保留线索失败，请稍后重试。'); }
    } finally { if (this.reqAlive(e, s) && seq === this.sniffSeq) { this.clueBusyUris = this.clueBusyUris.filter((u: string) => u !== item.uri); } }
  }
  private subtitleText(): string {
    if (this.activeTab === 'library') { return this.libLoaded ? `片库 ${this.libTotal} 位` : '片库创作者与作品'; }
    return this.discLoaded ? `站外热榜 · 未收录 ${this.discTotal} 位` : '站外热榜与未收录发现';
  }
  private discSubline(item: DiscoverCreator): string {
    if (item.platform.length > 0 && item.handles.length > 0) { return `${item.platform} · ${item.handles[0]}`; }
    return item.platform.length > 0 ? item.platform : (item.handles.length > 0 ? item.handles[0] : '站外未收录');
  }

  @Builder
  More(tab: string, busy: boolean) {
    Text(busy ? '加载中…' : '加载更多')
      .fontSize(13).fontColor(Theme.ACCENT_INK).width('100%').height(44).textAlign(TextAlign.Center)
      .onClick(() => { if (!busy) { this.loadTab(tab, true); } })
  }

  @Builder
  StateBox(msg: string, sub: string, isErr: boolean, tab: string) {
    Column({ space: 8 }) {
      Text(msg).fontSize(13.5).fontWeight(FontWeight.Medium).fontColor(isErr ? Theme.DANGER : Theme.TEXT)
      if (sub.length > 0) { Text(sub).fontSize(12).fontColor(Theme.TEXT_DIM) }
      if (isErr) {
        Text('重试').fontSize(13).fontColor(Theme.ON_ACCENT).padding({ left: 18, right: 18, top: 8, bottom: 8 })
          .borderRadius(Theme.R_PILL).linearGradient(Theme.ctaGradient()).onClick(() => { this.loadTab(tab); })
      }
    }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
  }

  @Builder
  LibCard(item: LibCreator) {
    Column() {
      CreatorCollageStage({
        urls: item.previews, title: item.name, subline: item.platform,
        badge: `${item.item_count} 部`, subBadge: this.isLibSub(item.id) ? '追更中' : ''
      }).onClick(() => { this.toggleLibExpand(item); })
      Row({ space: 8 }) {
        Text(this.expandedLibId === item.id ? '收起作品 ▴' : '查看作品 ▾').fontSize(12).fontColor(Theme.ACCENT_INK).onClick(() => { this.toggleLibExpand(item); })
        Blank()
        if (this.isAdmin) {
          Text('嗅探').fontSize(11.5).fontColor(Theme.TEXT).padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD_HI).border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
            .onClick(() => { const b: SniffLibBody = { limit: 20 }; this.runSniff(item.name, `/api/v1/creators/${item.id}/sniff`, JSON.stringify(b)); })
          Text(this.isLibSub(item.id) ? '已追更' : '追更').fontSize(11.5).fontColor(this.isLibSub(item.id) ? Theme.ACCENT_INK : Theme.TEXT)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 }).backgroundColor(this.isLibSub(item.id) ? Theme.accentAlpha(0.20) : Theme.CARD_HI)
            .border({ width: 0.75, color: this.isLibSub(item.id) ? Theme.inkAlpha(0.48) : Theme.STROKE }).borderRadius(Theme.R_PILL)
            .opacity(this.busyKey === `ls-${item.id}` ? 0.5 : 1)
            .onClick(() => {
              const nextSub: boolean = !this.isLibSub(item.id);
              const b: SubLibBody = { subscribed: nextSub };
              this.postSub(`ls-${item.id}`, `/api/v1/creators/${item.id}/subscribe`, JSON.stringify(b), nextSub, item.name, (ok: boolean) => {
                const next: number[] = this.subscribedIds.filter((v: number) => v !== item.id);
                if (ok) { next.push(item.id); }
                this.subscribedIds = next;
              });
            })
        }
      }.width('100%').padding({ left: 12, right: 12, top: 10, bottom: 10 }).alignItems(VerticalAlign.Center)
      if (this.expandedLibId === item.id) {
        Column({ space: 8 }) {
          Divider().color(Theme.STROKE).strokeWidth(0.5)
          Text(`${item.name} · 片库作品`).fontSize(12).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT_DIM)
          if (this.worksLoading) { Text('正在加载作品…').fontSize(12).fontColor(Theme.TEXT_FAINT) }
          else if (this.worksError.length > 0) { Text(this.worksError).fontSize(12).fontColor(Theme.DANGER) }
          else if (this.worksList.length === 0) { Text('名下暂无可见作品').fontSize(12).fontColor(Theme.TEXT_FAINT) }
          else {
            ForEach(this.worksList, (w: CreatorWork, idx: number) => {
              Row({ space: 8 }) {
                Column({ space: 2 }) {
                  Text(w.title).fontSize(12.5).fontColor(Theme.TEXT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                  if (w.number.length > 0 && w.number !== w.title) { Text(w.number).fontSize(10.5).fontColor(Theme.TEXT_FAINT) }
                }.alignItems(HorizontalAlign.Start).layoutWeight(1)
                Text('›').fontSize(16).fontColor(Theme.TEXT_DIM)
              }.width('100%').padding({ left: 10, right: 10, top: 8, bottom: 8 }).backgroundColor(Theme.CARD_HI)
                .borderRadius(Theme.R_IMG).border({ width: 0.5, color: Theme.STROKE }).onClick(() => { this.openWork(w); })
            }, (w: CreatorWork, idx: number) => `w-${w.id}-${idx}`)
          }
        }.width('100%').padding({ left: 12, right: 12, bottom: 12 }).alignItems(HorizontalAlign.Start)
      }
    }.width('100%').backgroundColor(Theme.CARD).borderRadius(Theme.R_CARD).border({ width: 0.75, color: Theme.STROKE }).clip(true)
  }

  @Builder
  DiscoverCard(item: DiscoverCreator) {
    Column() {
      CreatorCollageStage({
        urls: item.previews, title: item.display_name, subline: this.discSubline(item),
        badge: item.trend_badge.length > 0 ? item.trend_badge : '站外热榜', subBadge: this.isDiscSub(item.key) ? '已追更' : '未收录'
      }).onClick(() => { this.expandedDiscKey = this.expandedDiscKey === item.key ? '' : item.key; })
      Row({ space: 8 }) {
        Text(this.expandedDiscKey === item.key ? '收起信息 ▴' : '站外详情 ▾').fontSize(12).fontColor(Theme.ACCENT_INK)
          .onClick(() => { this.expandedDiscKey = this.expandedDiscKey === item.key ? '' : item.key; })
        Blank()
        if (this.isAdmin) {
          Text('嗅探').fontSize(11.5).fontColor(Theme.TEXT).padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD_HI).border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
            .onClick(() => { const b: SniffDiscBody = { name: item.canonical_name, limit: 20 }; this.runSniff(item.display_name, '/api/v1/creators/discover/sniff', JSON.stringify(b)); })
          Text(this.isDiscSub(item.key) ? '已追更' : '追更').fontSize(11.5).fontColor(this.isDiscSub(item.key) ? Theme.ACCENT_INK : Theme.TEXT)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 }).backgroundColor(this.isDiscSub(item.key) ? Theme.accentAlpha(0.20) : Theme.CARD_HI)
            .border({ width: 0.75, color: this.isDiscSub(item.key) ? Theme.inkAlpha(0.48) : Theme.STROKE }).borderRadius(Theme.R_PILL)
            .opacity(this.busyKey === `ds-${item.key}` ? 0.5 : 1)
            .onClick(() => {
              const nextSub: boolean = !this.isDiscSub(item.key);
              const b: SubDiscBody = { canonical_name: item.canonical_name, display_name: item.display_name, kind: item.kind, platform: item.platform, subscribed: nextSub };
              this.postSub(`ds-${item.key}`, '/api/v1/creators/discover/subscribe', JSON.stringify(b), nextSub, item.display_name, (ok: boolean) => {
                const next: string[] = this.subscribedDiscKeys.filter((k: string) => k !== item.key);
                if (ok) { next.push(item.key); }
                this.subscribedDiscKeys = next;
              });
            })
        }
      }.width('100%').padding({ left: 12, right: 12, top: 10, bottom: 10 }).alignItems(VerticalAlign.Center)
      if (this.expandedDiscKey === item.key) {
        Column({ space: 6 }) {
          Divider().color(Theme.STROKE).strokeWidth(0.5)
          Text('站外热榜档案 · 尚未收录至片库').fontSize(11.5).fontWeight(FontWeight.Medium).fontColor(Theme.GOLD)
          if (item.canonical_name !== item.display_name) { Text(`规范名：${item.canonical_name}`).fontSize(12).fontColor(Theme.TEXT_DIM) }
          if (item.platform.length > 0 || item.kind.length > 0) { Text(`平台/分类：${item.platform || '—'} · ${item.kind || '—'}`).fontSize(12).fontColor(Theme.TEXT_DIM) }
          if (item.aliases.length > 0) { Text(`别名：${item.aliases.join(' / ')}`).fontSize(12).fontColor(Theme.TEXT_DIM) }
          if (item.handles.length > 0) { Text(`账号：${item.handles.join(' · ')}`).fontSize(12).fontColor(Theme.TEXT_DIM) }
          if (item.bio.length > 0) { Text(item.bio).fontSize(12).fontColor(Theme.TEXT_FAINT).lineHeight(18) }
        }.width('100%').padding({ left: 12, right: 12, bottom: 12 }).alignItems(HorizontalAlign.Start)
      }
    }.width('100%').backgroundColor(Theme.CARD).borderRadius(Theme.R_CARD).border({ width: 0.75, color: Theme.STROKE }).clip(true)
  }

  @Builder
  SniffOverlay() {
    Column() {
      Column({ space: 10 }) {
        Row() {
          Text(`资源嗅探 · ${this.sniffTitle}`).fontSize(15).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT)
            .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
          Text('关闭').fontSize(12).fontColor(Theme.TEXT_DIM).padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD_HI).borderRadius(Theme.R_PILL).border({ width: 0.6, color: Theme.STROKE }).onClick(() => { this.closeSniff(); })
        }.width('100%')
        if (this.sniffLoading) { Text('正在跨源嗅探资源…').fontSize(12.5).fontColor(Theme.TEXT_DIM).padding({ top: 18, bottom: 18 }) }
        else if (this.sniffError.length > 0) { Text(this.sniffError).fontSize(12.5).fontColor(Theme.DANGER).padding({ top: 8, bottom: 8 }) }
        else if (this.sniffItems.length === 0) { Text(this.sniffNote.length > 0 ? this.sniffNote : '暂未嗅探到可用资源线索').fontSize(12.5).fontColor(Theme.TEXT_DIM).padding({ top: 14, bottom: 14 }) }
        else {
          Scroll() {
            Column({ space: 8 }) {
              ForEach(this.sniffItems, (si: SniffItem, idx: number) => {
                Row({ space: 8 }) {
                  Column({ space: 3 }) {
                    Text(si.title).fontSize(12.5).fontColor(Theme.TEXT).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
                    Text(`${si.source.length > 0 ? si.source : '公开源'}${si.size_text.length > 0 ? ` · ${si.size_text}` : ''}`)
                      .fontSize(11).fontColor(Theme.TEXT_FAINT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                  }.alignItems(HorizontalAlign.Start).layoutWeight(1)
                  if (si.uri.length > 0) {
                    Text(this.clueDoneUris.indexOf(si.uri) >= 0 ? '已留存' : (this.clueBusyUris.indexOf(si.uri) >= 0 ? '保存中…' : '留存线索'))
                      .fontSize(11.5).fontColor(this.clueDoneUris.indexOf(si.uri) >= 0 ? Theme.TEXT_DIM : Theme.ACCENT_INK)
                      .padding({ left: 10, right: 10, top: 6, bottom: 6 }).backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.42) }).borderRadius(Theme.R_PILL).onClick(() => { this.keepClue(si); })
                  }
                }.width('100%').padding(10).backgroundColor(Theme.CARD_HI).borderRadius(Theme.R_IMG).border({ width: 0.5, color: Theme.STROKE })
              }, (si: SniffItem, idx: number) => `sn-${idx}-${si.title}`)
            }
          }.constraintSize({ maxHeight: 360 })
        }
      }.width('100%').padding(14).backgroundColor(Theme.BG_RAISED).borderRadius(Theme.R_CARD).border({ width: 0.75, color: Theme.STROKE_HI })
    }.width('100%').height('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD }).justifyContent(FlexAlign.Center).backgroundColor(Theme.alphaOf(Theme.BG, 0.78))
  }

  @Builder
  TabPill(label: string, tab: string) {
    Text(label).fontSize(13).fontWeight(this.activeTab === tab ? FontWeight.Bold : FontWeight.Medium)
      .fontColor(this.activeTab === tab ? Theme.ACCENT_INK : Theme.TEXT_DIM).padding({ left: 16, right: 16, top: 7, bottom: 7 })
      .backgroundColor(this.activeTab === tab ? Theme.accentAlpha(0.22) : Theme.CARD)
      .border({ width: 0.75, color: this.activeTab === tab ? Theme.inkAlpha(0.48) : Theme.STROKE })
      .borderRadius(Theme.R_PILL).onClick(() => { this.switchTab(tab); })
  }

  build() {
    Stack() {
      Column() {
        Row({ space: 10 }) {
          Row() { Text('‹').fontSize(22).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT) }
            .width(36).height(36).borderRadius(18).justifyContent(FlexAlign.Center)
            .backgroundColor(Theme.CARD).border({ width: 0.75, color: Theme.STROKE }).onClick(() => { router.back(); })
          Column({ space: 2 }) {
            Text('创作者').fontSize(Theme.T_TITLE).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT)
            Text(this.subtitleText()).fontSize(Theme.T_META).fontColor(Theme.TEXT_FAINT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          }.alignItems(HorizontalAlign.Start).layoutWeight(1)
        }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: this.topInset + 8, bottom: 8 })
        Row({ space: 8 }) {
          this.TabPill('片库', 'library')
          this.TabPill('站外热榜', 'discover')
          Blank()
          Text('刷新').fontSize(12).fontColor(Theme.TEXT_DIM).padding({ left: 10, right: 10, top: 6, bottom: 6 })
            .backgroundColor(Theme.CARD).border({ width: 0.75, color: Theme.STROKE }).borderRadius(Theme.R_PILL)
            .onClick(() => { this.loadTab(this.activeTab); })
        }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 10 }).alignItems(VerticalAlign.Center)
        if (this.feedbackText.length > 0) {
          Row({ space: 8 }) {
            Text(this.feedbackText).fontSize(12).fontColor(Theme.ACCENT_INK).layoutWeight(1)
            Text('✕').fontSize(12).fontColor(Theme.TEXT_FAINT).onClick(() => { this.feedbackText = ''; })
          }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
        }
        if (this.loggedOut) {
          this.StateBox('请先登录账号', '登录或切换有效账号后将自动读取创作者列表。', false, 'library')
        } else if (this.activeTab === 'library') {
          if (this.libLoading && this.libItems.length === 0) { this.StateBox('正在加载片库创作者…', '', false, 'library') }
          else if (this.libError.length > 0 && this.libItems.length === 0) { this.StateBox(this.libError, '', true, 'library') }
          else if (this.libItems.length === 0) { this.StateBox('片库暂无创作者', '可切换至「站外热榜」发现未收录创作者。', false, 'library') }
          else {
            List({ space: 12 }) {
              ForEach(this.libItems, (item: LibCreator) => { ListItem() { this.LibCard(item) } }, (item: LibCreator) => `lib-${item.id}-${this.refreshed}`)
              if (this.libOffset < this.libTotal) { ListItem() { this.More('library', this.libLoading) } }
            }.width('100%').layoutWeight(1).padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() }).scrollBar(BarState.Off)
          }
        } else {
          if (this.discLoading && this.discItems.length === 0) { this.StateBox('正在加载站外热榜…', '', false, 'discover') }
          else if (this.discError.length > 0 && this.discItems.length === 0) { this.StateBox(this.discError, '', true, 'discover') }
          else if (this.discItems.length === 0) { this.StateBox('暂无站外未收录推荐', '请稍后刷新查看最新站外热榜。', false, 'discover') }
          else {
            List({ space: 12 }) {
              ForEach(this.discItems, (item: DiscoverCreator) => { ListItem() { this.DiscoverCard(item) } }, (item: DiscoverCreator) => `${item.key}-${this.refreshed}`)
              if (this.discOffset < this.discTotal) { ListItem() { this.More('discover', this.discLoading) } }
            }.width('100%').layoutWeight(1).padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() }).scrollBar(BarState.Off)
          }
        }
      }.width('100%').height('100%')
      if (this.sniffOpen && this.isAdmin) { this.SniffOverlay() }
    }.width('100%').height('100%').backgroundColor(Theme.BG).expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
