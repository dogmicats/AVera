import { router } from '@kit.ArkUI';
import { httpGet, httpPost, HttpError } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { DramaCatalog } from './DramaCatalog';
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
  safeDramaText
} from './DramaLibrary';

interface ShortDramaFeed {
  id: number;
  name: string;
  mode: string;
  count: number;
  updated_at: string;
  warning: string;
}

interface ShortDramaEpisode {
  id: number;
  label: string;
  title: string;
  sources: string[];
  kind: string;
  size_text: string;
  saved: boolean;
}

interface ShortDramaItem {
  key: string;
  title: string;
  following: boolean;
  rank: number;
  ranked: boolean;
  rank_source: string;
  episode_count: number;
  sources: string[];
  episodes: ShortDramaEpisode[];
  poster_url: string;
  library?: DramaLibraryInfo;
}

interface FeedAction {
  id: number;
  action: string;
  address?: string;
  receipt?: string;
}

interface FeedReceipt { id: number; receipt: string; }
interface FeedPreview extends FeedReceipt {
  host: string;
  previous: number;
  overlap: number;
  count: number;
  titles: string[];
}

interface ShortDramaState {
  feed_tools?: boolean;
  feed_preview?: FeedPreview;
  feed_undo?: FeedReceipt;
  catalog_available: boolean;
  can_fetch: boolean;
  feeds: ShortDramaFeed[];
  items: ShortDramaItem[];
  message: string;
}

interface ImportPayload {
  name: string;
  content: string;
}

interface FollowPayload {
  key: string;
  enabled: boolean;
}

interface SelectionPayload {
  id: number;
}

interface EmptyPayload {}

function sanitizeNotice(raw: Object | undefined | null): string {
  return safeDramaText(raw, 240);
}

function normalizeMode(raw: Object | undefined | null): string {
  if (raw === 'feed' || raw === 'paste' || raw === 'index') {
    return raw as string;
  }
  return 'paste';
}

function modeLabel(mode: string): string {
  if (mode === 'feed') {
    return '公开源';
  }
  if (mode === 'index') {
    return '索引源';
  }
  return '粘贴列表';
}

function normalizeKind(raw: Object | undefined | null): string {
  if (raw === 'magnet' || raw === 'ed2k' || raw === 'page') {
    return raw as string;
  }
  return 'page';
}

function kindLabel(kind: string): string {
  if (kind === 'magnet') {
    return '磁力';
  }
  if (kind === 'ed2k') {
    return '电驴';
  }
  return '资料';
}

function toSafeNum(raw: Object | undefined | null): number {
  if (typeof raw === 'number' && isFinite(raw)) {
    return raw;
  }
  if (typeof raw === 'string') {
    const n: number = Number(raw);
    return isFinite(n) ? n : 0;
  }
  return 0;
}

function normalizeStringList(raw: Object | undefined | null): string[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const src: Object[] = raw as Object[];
  const out: string[] = [];
  for (let i: number = 0; i < src.length; i++) {
    const cleaned: string = sanitizeNotice(src[i]);
    if (cleaned.length > 0) {
      out.push(cleaned);
    }
  }
  return out;
}

function formatUpdatedAt(raw: string): string {
  const trimmed: string = raw.trim();
  if (trimmed.length === 0) {
    return '';
  }
  const parsed: Date = new Date(trimmed);
  if (isNaN(parsed.getTime())) {
    return sanitizeNotice(trimmed).substring(0, 20);
  }
  const mm: string = `${parsed.getMonth() + 1}`.padStart(2, '0');
  const dd: string = `${parsed.getDate()}`.padStart(2, '0');
  const hh: string = `${parsed.getHours()}`.padStart(2, '0');
  const min: string = `${parsed.getMinutes()}`.padStart(2, '0');
  return `${mm}-${dd} ${hh}:${min}`;
}

function parseState(rawText: string): ShortDramaState {
  const obj: Record<string, Object> = JSON.parse(rawText) as Record<string, Object>;
  const feeds: ShortDramaFeed[] = [];
  const rawFeeds: Object | undefined = obj['feeds'];
  if (Array.isArray(rawFeeds)) {
    const list: Object[] = rawFeeds as Object[];
    for (let i: number = 0; i < list.length; i++) {
      const f = list[i] as Record<string, Object>;
      if (f === undefined || f === null) {
        continue;
      }
      const name: string = sanitizeNotice(f['name']);
      feeds.push({
        id: Math.max(0, Math.trunc(toSafeNum(f['id']))),
        name: name.length > 0 ? name : '未命名来源',
        mode: normalizeMode(f['mode']),
        count: Math.max(0, Math.trunc(toSafeNum(f['count']))),
        updated_at: typeof f['updated_at'] === 'string' ? (f['updated_at'] as string) : '',
        warning: sanitizeNotice(f['warning'])
      });
    }
  }

  const items: ShortDramaItem[] = [];
  const rawItems: Object | undefined = obj['items'];
  if (Array.isArray(rawItems)) {
    const list: Object[] = rawItems as Object[];
    for (let i: number = 0; i < list.length; i++) {
      const it = list[i] as Record<string, Object>;
      if (it === undefined || it === null) {
        continue;
      }
      const rawKey: Object | undefined = it['key'];
      const key: string = (typeof rawKey === 'string' && (rawKey as string).trim().length > 0)
        ? (rawKey as string).trim()
        : `drama-${i}`;
      const title: string = sanitizeNotice(it['title']);
      const episodes: ShortDramaEpisode[] = [];
      const rawEps: Object | undefined = it['episodes'];
      if (Array.isArray(rawEps)) {
        const epList: Object[] = rawEps as Object[];
        for (let j: number = 0; j < epList.length; j++) {
          const ep = epList[j] as Record<string, Object>;
          if (ep === undefined || ep === null) {
            continue;
          }
          const label: string = sanitizeNotice(ep['label']);
          episodes.push({
            id: Math.max(0, Math.trunc(toSafeNum(ep['id']))),
            label: label.length > 0 ? label : '分集',
            title: sanitizeNotice(ep['title']),
            sources: normalizeStringList(ep['sources']),
            kind: normalizeKind(ep['kind']),
            size_text: sanitizeNotice(ep['size_text']),
            saved: Boolean(ep['saved'])
          });
        }
      }
      items.push({
        key: key,
        title: title.length > 0 ? title : '未命名剧目',
        following: Boolean(it['following']),
        rank: Math.max(0, Math.trunc(toSafeNum(it['rank']))),
        ranked: Boolean(it['ranked']),
        rank_source: sanitizeNotice(it['rank_source']),
        episode_count: Math.max(0, Math.trunc(toSafeNum(it['episode_count']))),
        sources: normalizeStringList(it['sources']),
        episodes: episodes,
        poster_url: safeDramaPosterUrl(it['poster_url']),
        library: parseDramaLibrary(it['library'])
      });
    }
  }

  return {
    catalog_available: obj['catalog_available'] === true,
    feed_tools: obj['feed_tools'] === true,
    feed_preview: obj['feed_preview'] as FeedPreview | undefined,
    feed_undo: obj['feed_undo'] as FeedReceipt | undefined,
    can_fetch: Boolean(obj['can_fetch']),
    feeds: feeds,
    items: items,
    message: sanitizeNotice(obj['message'])
  };
}

function extractSafeConflictMessage(rawBody: string): string {
  const trimmed: string = rawBody.trim();
  if (trimmed.length === 0) {
    return '';
  }
  let candidate: string = trimmed;
  if (trimmed.startsWith('{')) {
    try {
      const parsed: Record<string, Object> = JSON.parse(trimmed) as Record<string, Object>;
      const detail: Object | undefined = parsed['detail'] ?? parsed['message'];
      candidate = typeof detail === 'string' ? (detail as string) : '';
    } catch (_ignored) {
      candidate = '';
    }
  }
  const cleaned: string = sanitizeNotice(candidate);
  if (/^[\u4e00-\u9fff][^<>\r\n]{1,110}$/.test(cleaned)) {
    return cleaned;
  }
  return '';
}

function toSafeError(err: Object, fallback: string, forSniff: boolean): string {
  if (err instanceof HttpError) {
    const code: number = err.code;
    if (code === 401) {
      return '登录状态已失效，请重新登录后再试。';
    }
    if (code === 403) {
      return forSniff
        ? '当前账号无拉取外部来源权限，你可以直接在来源管理中粘贴剧目列表。'
        : '当前账号暂无查看或操作热门短剧的权限，请切换有权限账号或联系管理员。';
    }
    if (code === 404) {
      return '当前服务端暂未开启热门短剧功能，请确认服务端已升级并启用后再试。';
    }
    if (code === 409) {
      const safeMsg: string = extractSafeConflictMessage(err.message);
      return safeMsg.length > 0 ? safeMsg : fallback;
    }
    if (code === 408 || code === 504) {
      return '连接超时，已保留现有列表，请稍后重试。';
    }
    if (code === 413) {
      return '提交内容过长，请精简后再试。';
    }
    if (code === 400 || code === 422) {
      return '输入内容格式不正确，请检查后再试。';
    }
    if (code === 429) {
      return '操作过于频繁，请稍等片刻再试。';
    }
    if (code >= 500) {
      return '服务暂时繁忙，已保留现有列表，请稍后重试。';
    }
  }
  return fallback;
}

@Entry
@Component
struct ShortDramaPage {
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaUserName') @Watch('onAccountChange') userName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountChange') userRole: string = '';
  @StorageProp('averaIsAdmin') @Watch('onAccountChange') storageAdmin: boolean = false;
  @State sessionEpoch: number = 0;

  @State state: ShortDramaState | undefined = undefined;
  @State loading: boolean = false;
  @State busyType: string = '';
  @State busyTarget: string = '';
  @State errorText: string = '';
  @State errorCanRetrySniff: boolean = false;
  @State feedbackText: string = '';

  @State manual: boolean = false;
  @State onlyFollowing: boolean = false;
  @State expandedKeys: string[] = [];

  @State sourcesOpen: boolean = false;
  @State sourceName: string = '';
  @State sourceContent: string = '';
  @State confirmRemoveId: number = -1;
  @State repairId: number = -1;
  @State feedAddress: string = '';
  @State previewReceipt: string = '';
  @State loggedOut: boolean = false;
  @State hubLibraryItems: Record<string, Object>[] = [];
  @State hubUnread: number = 0;
  @State hubBusyKey: string = '';

  private alive: boolean = true;
  private epoch: number = 0;
  private latestSeq: number = 0;
  private appliedSeq: number = 0;
  private boundSession: AccountSession = Store.I.captureSession();

  aboutToAppear(): void {
    this.alive = true;
    this.resetForSession();
    this.loadDramaHub();
  }

  private async loadDramaHub(): Promise<void> {
    if (!this.hasActiveSession()) { return; }
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/short-dramas/hub`, Store.I.token);
      const parsed: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const list: Object[] = Array.isArray(parsed['library_items']) ? (parsed['library_items'] as Object[]) : [];
      const out: Record<string, Object>[] = [];
      for (let i: number = 0; i < list.length; i++) {
        if (list[i] !== undefined && list[i] !== null && typeof list[i] === 'object') {
          out.push(list[i] as Record<string, Object>);
        }
      }
      this.hubLibraryItems = out;
      this.hubUnread = typeof parsed['library_unread'] === 'number' ? (parsed['library_unread'] as number) : 0;
    } catch (_err) {}
  }

  private async hubToggleFollow(key: string, enabled: boolean): Promise<void> {
    if (key.length === 0 || this.hubBusyKey.length > 0) { return; }
    this.hubBusyKey = key;
    try {
      await httpPost(`${Store.I.user}/api/v1/short-dramas/library/follow`, Store.I.token,
        JSON.stringify({ key: key, enabled: enabled }));
      await this.loadDramaHub();
      this.feedbackText = enabled ? '已开启片库短剧追更' : '已取消追更';
    } catch (_err) {
      this.feedbackText = '更新追更状态失败';
    } finally {
      this.hubBusyKey = '';
    }
  }

  private async hubSniffLocal(key: string, title: string): Promise<void> {
    if (key.length === 0 || this.hubBusyKey.length > 0) { return; }
    this.hubBusyKey = key;
    try {
      const raw: string = await httpPost(`${Store.I.user}/api/v1/short-dramas/library/sniff`, Store.I.token,
        JSON.stringify({ key: key }));
      const res: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const missing: number = typeof res['missing_count'] === 'number' ? (res['missing_count'] as number) : 0;
      const cands: Object[] = Array.isArray(res['candidates']) ? (res['candidates'] as Object[]) : [];
      await this.loadDramaHub();
      this.feedbackText = cands.length > 0
        ? `《${title}》发现 ${cands.length} 条可用新集候选（缺 ${missing} 集），可前往站外补集挑选`
        : (missing > 0 ? `《${title}》当前缺 ${missing} 集，暂未嗅探到新集源` : `《${title}》分集已齐全，暂无缺失`);
    } catch (_err) {
      this.feedbackText = '嗅探新集失败，请稍后重试';
    } finally {
      this.hubBusyKey = '';
    }
  }

  onPageShow(): void {
    if (!Store.I.isSessionCurrent(this.boundSession) || !this.hasActiveSession()) {
      this.resetForSession();
    }
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.epoch++;
  }

  private hasActiveSession(): boolean {
    return Store.I.ready && Store.I.user.length > 0 && Store.I.token.trim().length > 0;
  }

  private onAccountChange(): void {
    if (!this.alive) {
      return;
    }
    if (!Store.I.isSessionCurrent(this.boundSession) || !this.hasActiveSession()) {
      this.resetForSession();
    }
  }

  private resetForSession(): void {
    this.epoch++;
    this.sessionEpoch++;
    this.latestSeq = 0;
    this.appliedSeq = 0;
    this.boundSession = Store.I.captureSession();
    this.state = undefined;
    this.loading = false;
    this.busyType = '';
    this.busyTarget = '';
    this.errorText = '';
    this.errorCanRetrySniff = false;
    this.feedbackText = '';
    this.manual = false;
    this.onlyFollowing = false;
    this.expandedKeys = [];
    this.sourcesOpen = false;
    this.sourceName = '';
    this.sourceContent = '';
    this.editFeed(-1);
    this.confirmRemoveId = -1;
    if (!this.hasActiveSession()) {
      this.loggedOut = true;
      return;
    }
    this.loggedOut = false;
    this.fetchState();
  }

  private isBusy(): boolean {
    return this.busyType.length > 0;
  }

  private canFetchNow(): boolean {
    return this.state !== undefined && this.state.can_fetch;
  }

  private isExpanded(key: string): boolean {
    return this.expandedKeys.indexOf(key) >= 0;
  }

  private toggleExpand(key: string): void {
    const next: string[] = [];
    let found: boolean = false;
    for (let i: number = 0; i < this.expandedKeys.length; i++) {
      if (this.expandedKeys[i] === key) {
        found = true;
      } else {
        next.push(this.expandedKeys[i]);
      }
    }
    if (!found) {
      next.push(key);
    }
    this.expandedKeys = next;
  }

  private async fetchState(): Promise<void> {
    if (!this.hasActiveSession()) {
      this.loggedOut = true;
      return;
    }
    const reqEpoch: number = this.epoch;
    const reqSession: AccountSession = this.boundSession;
    const seq: number = ++this.latestSeq;
    const baseUrl: string = Store.I.user;
    const token: string = Store.I.token;

    this.loading = true;
    this.errorText = '';
    this.errorCanRetrySniff = false;

    try {
      const raw: string = await httpGet(`${baseUrl}/api/v1/short-dramas`, token);
      if (!this.alive || reqEpoch !== this.epoch || !Store.I.isSessionCurrent(reqSession) || seq !== this.latestSeq) {
        return;
      }
      this.appliedSeq = seq;
      const next: ShortDramaState = parseState(raw);
      this.state = next;
      this.feedbackText = next.message;
      this.errorText = '';
    } catch (err) {
      if (!this.alive || reqEpoch !== this.epoch || !Store.I.isSessionCurrent(reqSession) || seq !== this.latestSeq) {
        return;
      }
      const fallback: string = this.state !== undefined
        ? '刷新失败，已保留现有列表，请稍后重试。'
        : '暂时无法加载热门短剧，请检查网络后重试。';
      this.errorText = toSafeError(err as Object, fallback, false);
    } finally {
      if (this.alive && reqEpoch === this.epoch && Store.I.isSessionCurrent(reqSession) && seq === this.latestSeq) {
        this.loading = false;
      }
    }
  }

  private async runPost(path: string, bodyJson: string, bType: string, bTarget: string,
    fallbackErr: string, onOk?: (next: ShortDramaState) => void): Promise<void> {
    if (!this.hasActiveSession()) {
      this.loggedOut = true;
      return;
    }
    const reqEpoch: number = this.epoch;
    const reqSession: AccountSession = this.boundSession;
    const seq: number = ++this.latestSeq;
    const baseUrl: string = Store.I.user;
    const token: string = Store.I.token;

    this.loading = false;
    this.busyType = bType;
    this.busyTarget = bTarget;
    this.errorText = '';
    this.errorCanRetrySniff = false;

    try {
      const timeoutMs: number = bType === 'sniff' ? 45000 : 25000;
      const raw: string = await httpPost(`${baseUrl}${path}`, token, bodyJson, timeoutMs);
      if (!this.alive || reqEpoch !== this.epoch || !Store.I.isSessionCurrent(reqSession) || seq < this.appliedSeq) {
        return;
      }
      this.appliedSeq = seq;
      const next: ShortDramaState = parseState(raw);
      this.state = next;
      this.feedbackText = next.message;
      this.errorText = '';
      this.errorCanRetrySniff = false;
      if (onOk !== undefined) {
        onOk(next);
      }
    } catch (err) {
      if (!this.alive || reqEpoch !== this.epoch || !Store.I.isSessionCurrent(reqSession) || seq < this.appliedSeq) {
        return;
      }
      this.errorText = toSafeError(err as Object, fallbackErr, bType === 'sniff');
      this.errorCanRetrySniff = bType === 'sniff';
    } finally {
      if (this.alive && reqEpoch === this.epoch && Store.I.isSessionCurrent(reqSession) && seq === this.latestSeq) {
        this.busyType = '';
        this.busyTarget = '';
      }
    }
  }

  private handleSniff(): void {
    if (!this.canFetchNow() || this.isBusy() || this.loading) {
      return;
    }
    const empty: EmptyPayload = {};
    this.runPost(
      '/api/v1/short-dramas/sniff',
      JSON.stringify(empty),
      'sniff',
      '',
      '嗅探更新失败，已保留现有结果，请稍后重试。'
    );
  }

  private editFeed(id: number): void {
    this.repairId = id;
    this.feedAddress = '';
    this.previewReceipt = '';
    this.confirmRemoveId = -1;
  }

  private previewReady(id: number): boolean {
    const preview = this.state?.feed_preview;
    return !!preview && this.repairId === id && id === preview.id && this.previewReceipt.length > 0 &&
      preview.receipt === this.previewReceipt;
  }

  private updateFeed(id: number, action: string): void {
    if (this.isBusy() || !this.canFetchNow() || this.loading || !this.state?.feed_tools) { return; }
    const payload: FeedAction = { id: id, action: action };
    if (action === 'preview') {
      if (!this.feedAddress.trim()) { return; }
      payload.address = this.feedAddress.trim();
    } else if (action === 'replace') {
      if (!this.previewReady(id)) { return; }
      payload.receipt = this.previewReceipt;
    } else if (action === 'undo') {
      if (this.state?.feed_undo?.id !== id) { return; }
      payload.receipt = this.state.feed_undo.receipt;
    }
    this.runPost('/api/v1/short-dramas/feed', JSON.stringify(payload), 'feed', id.toString(),
      '未收到确认，请刷新后核对这份来源。', (next: ShortDramaState) => {
        if (action === 'preview') {
          this.previewReceipt = next.feed_preview?.receipt || '';
        } else {
          this.editFeed(-1);
        }
      });
  }

  @Builder
  FeedButton(title: string, doAction: () => void) {
    Text(title).fontSize(12).fontColor(Theme.ACCENT_INK).constraintSize({ minHeight: 38 })
      .padding({ left: 12, right: 12, top: 6, bottom: 6 }).borderRadius(Theme.R_PILL)
      .backgroundColor(Theme.ACCENT_SOFT).margin({ right: 6, bottom: 6 })
      .enabled(!this.isBusy() && !this.loading).onClick(doAction)
  }

  @Builder
  RepairFeed(id: number) {
    Flex({ wrap: FlexWrap.Wrap }) {
      if (this.repairId !== id) {
        this.FeedButton('重试此来源', () => { this.updateFeed(id, 'retry'); })
        this.FeedButton('更换地址', () => { this.editFeed(id); })
        if (this.state?.feed_undo?.id === id) {
          this.FeedButton('撤回换址', () => { this.updateFeed(id, 'undo'); })
          Text('10 分钟内可撤回，请先不要刷新。').fontSize(12).fontColor(Theme.TEXT_DIM)
        }
      } else {
        TextInput({ text: this.feedAddress, placeholder: '新榜单的 HTTPS 地址' })
          .width('100%').maxLength(1800).fontSize(14).backgroundColor(Theme.BG)
          .fontColor(Theme.TEXT).placeholderColor(Theme.TEXT_DIM).enabled(!this.isBusy())
          .margin({ bottom: 8 }).onChange((value: string) => {
            this.feedAddress = value;
            this.previewReceipt = '';
          })
        if (this.previewReady(id) && this.state?.feed_preview) {
          Text(`${this.state.feed_preview.host} · 读到 ${this.state.feed_preview.count} 条，` +
            `原来的 ${this.state.feed_preview.previous} 部中有 ${this.state.feed_preview.overlap} 部同名。\n` +
            this.state.feed_preview.titles.join('、') + '\n替换仅影响这份榜单，追更和留存保留。')
            .fontColor(this.state.feed_preview.overlap ? Theme.TEXT : Theme.GOLD)
            .fontSize(13).lineHeight(20).width('100%').margin({ bottom: 8 })
          this.FeedButton('确认替换', () => { this.updateFeed(id, 'replace'); })
        } else {
          this.FeedButton('试读榜单', () => { this.updateFeed(id, 'preview'); })
        }
        this.FeedButton('取消换址', () => { this.editFeed(-1); })
      }
    }.width('100%')
  }

  private handleImport(): void {
    const content: string = this.sourceContent.trim();
    if (content.length === 0 || this.isBusy()) {
      return;
    }
    const payload: ImportPayload = {
      name: this.sourceName.trim(),
      content: content
    };
    this.runPost(
      '/api/v1/short-dramas/import',
      JSON.stringify(payload),
      'import',
      '',
      '添加来源失败，请检查内容后重试。',
      (next: ShortDramaState) => {
        this.sourceName = '';
        this.sourceContent = '';
        this.confirmRemoveId = -1;
        if (next.items.length > 0) {
          this.sourcesOpen = false;
        }
      }
    );
  }

  private handleFollow(item: ShortDramaItem): void {
    if (this.isBusy()) {
      return;
    }
    const payload: FollowPayload = {
      key: item.key,
      enabled: !item.following
    };
    this.runPost(
      '/api/v1/short-dramas/follow',
      JSON.stringify(payload),
      'follow',
      item.key,
      '更新追更状态失败，请稍后重试。'
    );
  }

  private openLocalVersion(ver: DramaLibraryVersion): void {
    if (!this.alive || !this.hasActiveSession() || !Store.I.isSessionCurrent(this.boundSession)) {
      return;
    }
    openDramaVersion(ver);
  }

  private handleKeep(ep: ShortDramaEpisode): void {
    if (ep.kind === 'page' || ep.saved || this.isBusy()) {
      return;
    }
    const payload: SelectionPayload = { id: ep.id };
    this.runPost(
      '/api/v1/short-dramas/keep',
      JSON.stringify(payload),
      'keep',
      `${ep.id}`,
      '留存到订阅池失败，请稍后重试。'
    );
  }

  private handleRemoveFeed(feedId: number): void {
    if (this.isBusy()) {
      return;
    }
    const payload: SelectionPayload = { id: feedId };
    this.runPost(
      '/api/v1/short-dramas/remove',
      JSON.stringify(payload),
      'remove',
      `${feedId}`,
      '移除来源失败，请稍后重试。',
      () => {
        this.confirmRemoveId = -1;
      }
    );
  }

  private visibleItems(): ShortDramaItem[] {
    if (this.state === undefined) {
      return [];
    }
    if (!this.onlyFollowing) {
      return this.state.items;
    }
    const out: ShortDramaItem[] = [];
    for (let i: number = 0; i < this.state.items.length; i++) {
      if (this.state.items[i].following) {
        out.push(this.state.items[i]);
      }
    }
    return out;
  }

  private followingCount(): number {
    if (this.state === undefined) {
      return 0;
    }
    let n: number = 0;
    for (let i: number = 0; i < this.state.items.length; i++) {
      if (this.state.items[i].following) {
        n++;
      }
    }
    return n;
  }

  private warningFeeds(): ShortDramaFeed[] {
    if (this.state === undefined) {
      return [];
    }
    const out: ShortDramaFeed[] = [];
    for (let i: number = 0; i < this.state.feeds.length; i++) {
      if (this.state.feeds[i].warning.length > 0) {
        out.push(this.state.feeds[i]);
      }
    }
    return out;
  }

  private savedEpisodeCount(item: ShortDramaItem): number {
    let n: number = 0;
    for (let i: number = 0; i < item.episodes.length; i++) {
      if (item.episodes[i].kind !== 'page' && item.episodes[i].saved) {
        n++;
      }
    }
    return n;
  }

  private hasKeepableEpisodes(item: ShortDramaItem): boolean {
    for (let i: number = 0; i < item.episodes.length; i++) {
      if (item.episodes[i].kind !== 'page') {
        return true;
      }
    }
    return false;
  }

  private summarySubtitle(): string {
    if (this.state === undefined) {
      return this.loading ? '正在读取已保存列表…' : '多来源短剧发现与追更';
    }
    const feedPart: string = this.state.feeds.length > 0 ? `${this.state.feeds.length} 个来源` : '尚未添加来源';
    const itemPart: string = this.state.items.length > 0 ? ` · ${this.state.items.length} 部剧目` : '';
    const fCount: number = this.followingCount();
    const followPart: string = fCount > 0 ? ` · ${fCount} 部追更` : '';
    return `${feedPart}${itemPart}${followPart}`;
  }

  @Builder
  HeaderBar() {
    Row({ space: 10 }) {
      Row() {
        Text('‹')
          .fontSize(22)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
      }
      .width(36)
      .height(36)
      .borderRadius(18)
      .justifyContent(FlexAlign.Center)
      .backgroundColor(Theme.CARD)
      .border({ width: 0.75, color: Theme.STROKE })
      .onClick(() => {
        router.back();
      })

      Column({ space: 2 }) {
        Text('热门短剧')
          .fontSize(Theme.T_TITLE)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
        Text(this.state?.catalog_available ? '剧目更新 · 追更与本地片源' : this.summarySubtitle())
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      .alignItems(HorizontalAlign.Start)
      .layoutWeight(1)
    }
    .width('100%')
    .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: this.topInset + 8, bottom: 10 })
    .alignItems(VerticalAlign.Center)
  }

  @Builder
  SourceManagerPanel(standaloneEmpty: boolean) {
    Column({ space: 12 }) {
      Row() {
        Column({ space: 3 }) {
          Text(standaloneEmpty ? '添加来源，开始发现热门短剧' : '管理来源')
            .fontSize(15)
            .fontWeight(FontWeight.Bold)
            .fontColor(Theme.TEXT)
          Text(this.canFetchNow()
            ? '每行粘贴一组剧名和链接，或一个公开 RSS / JSON 地址。请勿填写登录信息。'
            : '每行粘贴一组剧名和链接，也可以粘贴 RSS 或 JSON 内容。')
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .lineHeight(17)
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)

        if (!standaloneEmpty) {
          Text('收起')
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD_HI)
            .borderRadius(Theme.R_PILL)
            .border({ width: 0.5, color: Theme.STROKE })
            .onClick(() => {
              this.sourcesOpen = false;
            })
        }
      }
      .width('100%')
      .alignItems(VerticalAlign.Top)

      Column({ space: 6 }) {
        Text('来源名称（可选）')
          .fontSize(11.5)
          .fontColor(Theme.TEXT_DIM)
        TextInput({ text: this.sourceName, placeholder: '例如：周末追更单' })
          .height(40)
          .width('100%')
          .fontSize(13)
          .fontColor(Theme.TEXT)
          .placeholderColor(Theme.TEXT_FAINT)
          .backgroundColor(Theme.CARD_HI)
          .borderRadius(12)
          .border({ width: 0.75, color: Theme.STROKE })
          .padding({ left: 12, right: 12 })
          .enabled(this.busyType !== 'import')
          .onChange((val: string) => {
            this.sourceName = val;
          })
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)

      Column({ space: 6 }) {
        Text('榜单或剧目链接内容（支持多行）')
          .fontSize(11.5)
          .fontColor(Theme.TEXT_DIM)
        TextArea({
          text: this.sourceContent,
          placeholder: '剧名 第 1 集 链接…'
        })
          .height(104)
          .width('100%')
          .fontSize(13)
          .fontColor(Theme.TEXT)
          .placeholderColor(Theme.TEXT_FAINT)
          .backgroundColor(Theme.CARD_HI)
          .borderRadius(12)
          .border({ width: 0.75, color: Theme.STROKE })
          .padding(10)
          .enabled(this.busyType !== 'import')
          .onChange((val: string) => {
            this.sourceContent = val;
          })
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)

      Row({ space: 10 }) {
        Text('同名摘录会替换原列表，已留在订阅池的内容不受影响。')
          .fontSize(11)
          .fontColor(Theme.TEXT_FAINT)
          .layoutWeight(1)

        Row() {
          Text(this.busyType === 'import' ? '正在添加…' : '+ 添加来源')
            .fontSize(12.5)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ON_ACCENT)
        }
        .height(36)
        .padding({ left: 16, right: 16 })
        .borderRadius(Theme.R_PILL)
        .linearGradient(Theme.ctaGradient())
        .opacity(this.isBusy() || this.sourceContent.trim().length === 0 ? 0.45 : 1)
        .onClick(() => {
          this.handleImport();
        })
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      if (this.state !== undefined && this.state.feeds.length > 0) {
        Column({ space: 8 }) {
          Divider().color(Theme.STROKE).strokeWidth(0.5)
          Row() {
            Text(`已添加来源（${this.state.feeds.length}）`)
              .fontSize(12.5)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.TEXT)
            Blank()
            Text('移除不影响订阅池')
              .fontSize(11)
              .fontColor(Theme.TEXT_FAINT)
          }
          .width('100%')

          ForEach(this.state.feeds, (feed: ShortDramaFeed) => {
            Column({ space: 8 }) {
              Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                Text(feed.name)
                  .fontSize(13)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                  .margin({ right: 6, bottom: 4 })
                Text(modeLabel(feed.mode))
                  .fontSize(10.5)
                  .fontColor(Theme.ACCENT_INK)
                  .padding({ left: 7, right: 7, top: 2, bottom: 2 })
                  .backgroundColor(Theme.accentAlpha(0.16))
                  .borderRadius(Theme.R_PILL)
                  .margin({ right: 6, bottom: 4 })
                Text(`${feed.count} 条`)
                  .fontSize(11)
                  .fontColor(Theme.TEXT_DIM)
                  .margin({ right: 6, bottom: 4 })
                if (formatUpdatedAt(feed.updated_at).length > 0) {
                  Text(`更新 ${formatUpdatedAt(feed.updated_at)}`)
                    .fontSize(11)
                    .fontColor(Theme.TEXT_FAINT)
                    .margin({ bottom: 4 })
                }
              }
              .width('100%')

              if (feed.warning.length > 0) {
                Text(`提示：${feed.warning}`)
                  .fontSize(11)
                  .fontColor(Theme.GOLD)
                  .lineHeight(16)
                  .width('100%')
              }

              if (feed.mode === 'feed' && this.state?.feed_tools && this.canFetchNow() && this.confirmRemoveId !== feed.id) {
                this.RepairFeed(feed.id)
              }
              Row({ space: 8 }) {
                Blank()
                if (this.confirmRemoveId === feed.id) {
                  Text('确认移除？')
                    .fontSize(11.5)
                    .fontColor(Theme.TEXT_DIM)
                  Text(this.busyType === 'remove' && this.busyTarget === `${feed.id}` ? '移除中…' : '确认移除')
                    .fontSize(11.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT)
                    .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                    .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.28))
                    .border({ width: 0.75, color: Theme.alphaOf(Theme.DANGER, 0.58) })
                    .borderRadius(Theme.R_PILL)
                    .opacity(this.isBusy() ? 0.5 : 1)
                    .onClick(() => {
                      this.handleRemoveFeed(feed.id);
                    })
                  Text('取消')
                    .fontSize(11.5)
                    .fontColor(Theme.TEXT_DIM)
                    .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                    .backgroundColor(Theme.CARD)
                    .border({ width: 0.5, color: Theme.STROKE })
                    .borderRadius(Theme.R_PILL)
                    .onClick(() => {
                      this.confirmRemoveId = -1;
                    })
                } else {
                  Text('移除')
                    .fontSize(11.5)
                    .fontColor(Theme.DANGER)
                    .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                    .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.12))
                    .border({ width: 0.5, color: Theme.alphaOf(Theme.DANGER, 0.35) })
                    .borderRadius(Theme.R_PILL)
                    .opacity(this.isBusy() ? 0.45 : 1)
                    .onClick(() => {
                      if (!this.isBusy()) {
                        this.editFeed(-1);
                        this.confirmRemoveId = feed.id;
                      }
                    })
                }
              }
              .width('100%')
              .alignItems(VerticalAlign.Center)
            }
            .width('100%')
            .padding(12)
            .backgroundColor(Theme.CARD_HI)
            .borderRadius(12)
            .border({ width: 0.5, color: Theme.STROKE })
          }, (feed: ShortDramaFeed) => `feed-${feed.id}-${feed.count}-${feed.warning.length}-${feed.updated_at}`)
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding(14)
    .backgroundColor(Theme.CARD)
    .borderRadius(Theme.R_CARD)
    .border({ width: 0.75, color: Theme.STROKE })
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

  private hasLibraryPanelContent(item: ShortDramaItem): boolean {
    return item.library !== undefined &&
      (item.library.episodes.length > 0 || item.library.note.length > 0 || item.episodes.length === 0);
  }

  private itemSourceSummary(item: ShortDramaItem): string {
    const parts: string[] = [];
    if (item.ranked && item.rank > 0) {
      parts.push(`${item.rank_source.length > 0 ? item.rank_source : '来源榜'} · 第 ${item.rank} 名`);
    }
    if (item.episode_count > 0) {
      parts.push(`${item.episode_count} 集`);
    }
    if (item.episodes.length > 0 && item.episodes.length !== item.episode_count) {
      parts.push(`${item.episodes.length} 条线索`);
    }
    if (item.sources.length > 0) {
      const shown: string = item.sources.slice(0, 2).join(' · ');
      parts.push(item.sources.length > 2 ? `${shown} +${item.sources.length - 2}` : shown);
    }
    return parts.join(' · ');
  }

  @Builder
  DramaCard(item: ShortDramaItem) {
    Column() {
      // 剧目摘要区
      Column({ space: 8 }) {
        Row({ space: 10 }) {
          DramaPoster({
            url: item.poster_url,
            title: item.title,
            rank: item.ranked ? item.rank : 0,
            posterWidth: 72,
            posterHeight: 102
          })

          Column({ space: 5 }) {
            Text(item.title)
              .fontSize(15)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
              .lineHeight(21)
              .maxLines(this.isExpanded(item.key) ? 4 : 2)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .width('100%')

            if (this.itemSourceSummary(item).length > 0) {
              Text(this.itemSourceSummary(item))
                .fontSize(12)
                .fontColor(Theme.TEXT_DIM)
                .lineHeight(17)
                .width('100%')
            }

            if (item.library !== undefined) {
              this.LibrarySummaryRow(item.library)
            }

            if (item.following || this.savedEpisodeCount(item) > 0) {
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
                if (this.savedEpisodeCount(item) > 0) {
                  Text(`${this.savedEpisodeCount(item)} 条已留在订阅池`)
                    .fontSize(10.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ACCENT_INK)
                    .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 })
                    .backgroundColor(Theme.accentAlpha(0.16))
                    .borderRadius(Theme.R_PILL)
                    .constraintSize({ maxWidth: '100%' })
                    .margin({ right: 6, bottom: 4 })
                }
              }
              .width('100%')
            }
          }
          .alignItems(HorizontalAlign.Start)
          .layoutWeight(1)
        }
        .width('100%')
        .alignItems(VerticalAlign.Top)
        .onClick(() => {
          this.toggleExpand(item.key);
        })

        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          Text(this.isExpanded(item.key) ? '收起分集 ▴' : '展开分集 ▾')
            .fontSize(12)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
            .textAlign(TextAlign.Center)
            .constraintSize({ minHeight: 38, maxWidth: '100%' })
            .padding({ left: 12, right: 12, top: 7, bottom: 7 })
            .backgroundColor(Theme.CARD_HI)
            .border({ width: 0.75, color: Theme.STROKE })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 6, bottom: 4 })
            .onClick(() => {
              this.toggleExpand(item.key);
            })

          Text(
            this.busyType === 'follow' && this.busyTarget === item.key
              ? '处理中…'
              : (item.following ? '取消追更' : '追更')
          )
            .fontSize(12)
            .fontWeight(item.following ? FontWeight.Normal : FontWeight.Medium)
            .fontColor(item.following ? Theme.TEXT : Theme.ACCENT_INK)
            .textAlign(TextAlign.Center)
            .constraintSize({ minHeight: 38, maxWidth: '100%' })
            .padding({ left: 12, right: 12, top: 7, bottom: 7 })
            .backgroundColor(item.following ? Theme.CARD_HI : Theme.ACCENT_SOFT)
            .border({
              width: 0.75,
              color: item.following ? Theme.STROKE : Theme.STROKE_HI
            })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 6, bottom: 4 })
            .opacity(this.isBusy() ? 0.5 : 1)
            .onClick(() => {
              this.handleFollow(item);
            })
        }
        .width('100%')
      }
      .width('100%')
      .padding(12)

      // 展开的分集与来源列表
      if (this.isExpanded(item.key)) {
        Column({ space: 8 }) {
          Divider().color(Theme.STROKE).strokeWidth(0.5)

          if (this.hasLibraryPanelContent(item)) {
            DramaEpisodePanel({
              library: item.library,
              legacyNumbers: [],
              newNumbers: [],
              sourceDisabled: false,
              emptyHint: item.episodes.length === 0 ? '当前暂无匹配的本地分集。' : '',
              onOpenVersion: (ver: DramaLibraryVersion) => {
                this.openLocalVersion(ver);
              }
            })
          }

          if (item.episodes.length === 0 && item.library === undefined) {
            Text('当前来源暂未列出具体分集')
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
              .width('100%')
              .textAlign(TextAlign.Center)
              .padding({ top: 8, bottom: 8 })
          } else if (item.episodes.length > 0) {
            if (this.hasLibraryPanelContent(item)) {
              Divider().color(Theme.STROKE).strokeWidth(0.5)
              Text(`来源线索（${item.episodes.length}）`)
                .fontSize(12)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.TEXT_DIM)
                .width('100%')
            }
            ForEach(item.episodes, (ep: ShortDramaEpisode, epIdx: number) => {
              Column({ space: 8 }) {
                Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                  Text(ep.label)
                    .fontSize(11.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ACCENT_INK)
                    .padding({ left: 7, right: 7, top: 2, bottom: 2 })
                    .backgroundColor(Theme.accentAlpha(0.16))
                    .borderRadius(8)
                    .margin({ right: 6, bottom: 4 })
                  Text(kindLabel(ep.kind))
                    .fontSize(10.5)
                    .fontColor(Theme.TEXT_DIM)
                    .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                    .backgroundColor(Theme.CARD)
                    .borderRadius(6)
                    .margin({ right: 6, bottom: 4 })
                  if (ep.size_text.length > 0) {
                    Text(ep.size_text)
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                      .margin({ bottom: 4 })
                  }
                }
                .width('100%')

                if (ep.title.length > 0 && ep.title !== ep.label) {
                  Text(ep.title)
                    .fontSize(12.5)
                    .fontColor(Theme.TEXT)
                    .lineHeight(18)
                    .width('100%')
                }

                Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center, justifyContent: FlexAlign.SpaceBetween }) {
                  Text(ep.sources.length > 0 ? `来源：${ep.sources.join(' · ')}` : '来源：未标注')
                    .fontSize(11)
                    .fontColor(Theme.TEXT_FAINT)
                    .lineHeight(16)
                    .margin({ right: 8, bottom: 4 })

                  if (ep.kind === 'page') {
                    Text('仅资料记录')
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                      .padding({ left: 9, right: 9, top: 5, bottom: 5 })
                      .backgroundColor(Theme.CARD)
                      .border({ width: 0.5, color: Theme.STROKE })
                      .borderRadius(Theme.R_PILL)
                      .margin({ bottom: 4 })
                  } else if (ep.saved) {
                    Text('✓ 已在订阅池')
                      .fontSize(11.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                      .backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.42) })
                      .borderRadius(Theme.R_PILL)
                      .margin({ bottom: 4 })
                  } else {
                    Text(
                      this.busyType === 'keep' && this.busyTarget === `${ep.id}`
                        ? '留存中…'
                        : '+ 留在订阅池'
                    )
                      .fontSize(11.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ON_ACCENT)
                      .constraintSize({ minHeight: 36, maxWidth: '100%' })
                      .textAlign(TextAlign.Center)
                      .padding({ left: 11, right: 11, top: 7, bottom: 7 })
                      .linearGradient(Theme.ctaGradient())
                      .borderRadius(Theme.R_PILL)
                      .opacity(this.isBusy() ? 0.45 : 1)
                      .margin({ bottom: 4 })
                      .onClick(() => {
                        this.handleKeep(ep);
                      })
                  }
                }
                .width('100%')
              }
              .width('100%')
              .padding(11)
              .backgroundColor(Theme.CARD_HI)
              .borderRadius(12)
              .border({ width: 0.5, color: Theme.STROKE })
            }, (ep: ShortDramaEpisode, epIdx: number) => `${item.key}-ep-${ep.id}-${epIdx}-${ep.saved ? 1 : 0}`)

            if (this.hasKeepableEpisodes(item)) {
              Text('留在订阅池的剧集不会自动下载。')
                .fontSize(11)
                .fontColor(Theme.TEXT_FAINT)
                .width('100%')
                .padding({ top: 2 })
            }
          }
        }
        .width('100%')
        .padding({ left: 12, right: 12, bottom: 12 })
      }
    }
    .width('100%')
    .backgroundColor(Theme.CARD)
    .borderRadius(Theme.R_CARD)
    .border({
      width: 0.75,
      color: this.isExpanded(item.key) ? Theme.inkAlpha(0.48) : Theme.STROKE
    })
  }

  build() {
    Column() {
      this.HeaderBar()

      if (this.loggedOut) {
        Column({ space: 10 }) {
          Text('请先登录账号')
            .fontSize(15)
            .fontWeight(FontWeight.Bold)
            .fontColor(Theme.TEXT)
          Text('热门短剧仅对当前登录账号展示。登录或切回有效账号后将自动读取。')
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
            .textAlign(TextAlign.Center)
            .lineHeight(18)
        }
        .width('100%')
        .layoutWeight(1)
        .padding({ left: 28, right: 28 })
        .justifyContent(FlexAlign.Center)
      } else if (this.state?.catalog_available) {
        DramaCatalog({
          manual: $manual,
          sessionEpoch: this.sessionEpoch,
          admin: this.canFetchNow(),
          firstSession: this.epoch === 1
        })
      }
      if (!this.loggedOut && (!this.state?.catalog_available || this.manual)) {
        Scroll() {
          Column({ space: 12 }) {
            // 顶部轻操作条：手动嗅探（仅 can_fetch 为真）+ 折叠管理来源 + 只看追更
            if (this.state !== undefined) {
              Column({ space: 8 }) {
                Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                  if (this.canFetchNow()) {
                    Row({ space: 5 }) {
                      SymbolGlyph($r('sys.symbol.arrow_clockwise'))
                        .fontSize(13)
                        .fontColor([Theme.ON_ACCENT])
                      Text(this.busyType === 'sniff' ? '嗅探中…' : '手动嗅探')
                        .fontSize(12.5)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.ON_ACCENT)
                    }
                    .constraintSize({ minHeight: 36, maxWidth: '100%' })
                    .padding({ left: 14, right: 14, top: 7, bottom: 7 })
                    .borderRadius(Theme.R_PILL)
                    .linearGradient(Theme.ctaGradient())
                    .opacity(this.isBusy() || this.loading ? 0.45 : 1)
                    .margin({ right: 8, bottom: 6 })
                    .onClick(() => {
                      this.handleSniff();
                    })
                  }

                  if (!(this.state.feeds.length === 0 && this.state.items.length === 0)) {
                    Row({ space: 5 }) {
                      SymbolGlyph($r('sys.symbol.slider_horizontal_2'))
                        .fontSize(12.5)
                        .fontColor([Theme.ACCENT_INK])
                      Text(this.sourcesOpen ? '收起管理来源 ▴' : '管理来源 ▾')
                        .fontSize(12.5)
                        .fontColor(Theme.TEXT)
                      if (this.state.feeds.length > 0) {
                        Text(`${this.state.feeds.length}`)
                          .fontSize(10.5)
                          .fontColor(Theme.ACCENT_INK)
                          .padding({ left: 6, right: 6, top: 1, bottom: 1 })
                          .backgroundColor(Theme.accentAlpha(0.18))
                          .borderRadius(Theme.R_PILL)
                      }
                    }
                    .constraintSize({ minHeight: 36, maxWidth: '100%' })
                    .padding({ left: 12, right: 12, top: 7, bottom: 7 })
                    .backgroundColor(Theme.CARD)
                    .border({ width: 0.75, color: this.sourcesOpen ? Theme.inkAlpha(0.45) : Theme.STROKE })
                    .borderRadius(Theme.R_PILL)
                    .margin({ right: 8, bottom: 6 })
                    .onClick(() => {
                      this.sourcesOpen = !this.sourcesOpen;
                    })
                  }

                  if (this.state.items.length > 0) {
                    Text(`只看追更 (${this.followingCount()})`)
                      .fontSize(12)
                      .fontWeight(this.onlyFollowing ? FontWeight.Medium : FontWeight.Normal)
                      .fontColor(this.onlyFollowing ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                      .constraintSize({ minHeight: 36, maxWidth: '100%' })
                      .padding({ left: 12, right: 12, top: 7, bottom: 7 })
                      .textAlign(TextAlign.Center)
                      .backgroundColor(this.onlyFollowing ? Theme.accentAlpha(0.20) : Theme.CARD)
                      .border({
                        width: 0.75,
                        color: this.onlyFollowing ? Theme.inkAlpha(0.46) : Theme.STROKE
                      })
                      .borderRadius(Theme.R_PILL)
                      .margin({ bottom: 6 })
                      .onClick(() => {
                        this.onlyFollowing = !this.onlyFollowing;
                      })
                  }
                }
                .width('100%')

                Text(
                  !this.state.can_fetch
                    ? '可以直接粘贴剧目列表。更新站外榜单需要管理员权限。'
                    : '追更的短剧排在前面。只保留你点选的资源。'
                )
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_FAINT)
                  .lineHeight(17)
                  .width('100%')
              }
              .width('100%')
              .padding(14)
              .backgroundColor(Theme.CARD)
              .borderRadius(Theme.R_CARD)
              .border({ width: 0.75, color: Theme.STROKE })
            }

            // 片库短剧本地追更中心（来自 /api/v1/short-dramas/hub，与站外榜单严格隔离）
            if (this.hubLibraryItems.length > 0) {
              Column({ space: 8 }) {
                Row() {
                  Text(`片库短剧追更（${this.hubLibraryItems.length} 部）`)
                    .fontSize(14).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT)
                  Blank()
                  if (this.hubUnread > 0) {
                    Text(`新增 ${this.hubUnread} 集`)
                      .fontSize(11).fontColor('#E6BC7B')
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor('#24E6BC7B').borderRadius(9)
                  }
                }.width('100%')

                ForEach(this.hubLibraryItems, (hd: Record<string, Object>, idx: number) => {
                  Row({ space: 10 }) {
                    Column({ space: 3 }) {
                      Text(typeof hd['title'] === 'string' ? (hd['title'] as string) : '未命名短剧')
                        .fontSize(13).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
                        .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                      Text(`已收 ${typeof hd['available'] === 'number' ? hd['available'] : (typeof hd['owned_count'] === 'number' ? hd['owned_count'] : (typeof hd['episode_count'] === 'number' ? hd['episode_count'] : 0))}${typeof hd['total'] === 'number' && (hd['total'] as number) > 0 ? '/' + (hd['total'] as number) : ''} 集${typeof hd['unread'] === 'number' && (hd['unread'] as number) > 0 ? ' · 新 +' + (hd['unread'] as number) : ''}${hd['following'] === true ? ' · 追更中' : ''}`)
                        .fontSize(11).fontColor(Theme.TEXT_DIM)
                    }.alignItems(HorizontalAlign.Start).layoutWeight(1)

                    Text('连刷')
                      .fontSize(11.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ON_ACCENT)
                      .padding({ left: 9, right: 9, top: 5, bottom: 5 })
                      .backgroundColor(Theme.ACCENT)
                      .borderRadius(9)
                      .onClick(() => {
                        const k: string = typeof hd['key'] === 'string' ? (hd['key'] as string) : '';
                        router.pushUrl({
                          url: 'pages/ShortsPage',
                          params: { mode: 'drama', dramaKey: k }
                        });
                      })

                    Text(hd['following'] === true ? '已追' : '追更')
                      .fontSize(11.5)
                      .fontColor(hd['following'] === true ? Theme.ON_ACCENT : Theme.ACCENT_INK)
                      .padding({ left: 9, right: 9, top: 5, bottom: 5 })
                      .backgroundColor(hd['following'] === true ? Theme.ACCENT : Theme.accentAlpha(0.18))
                      .borderRadius(9)
                      .onClick(() => {
                        const k: string = typeof hd['key'] === 'string' ? (hd['key'] as string) : '';
                        this.hubToggleFollow(k, hd['following'] !== true);
                      })

                    Text('查新集')
                      .fontSize(11.5)
                      .fontColor(Theme.TEXT)
                      .padding({ left: 9, right: 9, top: 5, bottom: 5 })
                      .backgroundColor(Theme.BG_RAISED)
                      .borderRadius(9)
                      .onClick(() => {
                        const k: string = typeof hd['key'] === 'string' ? (hd['key'] as string) : '';
                        const t: string = typeof hd['title'] === 'string' ? (hd['title'] as string) : '短剧';
                        this.hubSniffLocal(k, t);
                      })
                  }
                  .width('100%').padding(10).backgroundColor(Theme.CARD).borderRadius(12)
                  .border({ width: 0.75, color: Theme.STROKE })
                }, (hd: Record<string, Object>, idx: number) => `hd-${typeof hd['key'] === 'string' ? hd['key'] : idx}-${hd['following'] === true ? 1 : 0}`)
              }
              .width('100%').padding(12).backgroundColor(Theme.BG_RAISED).borderRadius(Theme.R_CARD)
              .border({ width: 0.75, color: Theme.STROKE })
            }

            // 操作反馈
            if (this.feedbackText.length > 0) {
              Row({ space: 8 }) {
                Text(this.feedbackText)
                  .fontSize(12)
                  .fontColor(Theme.TEXT)
                  .lineHeight(17)
                  .layoutWeight(1)
                Text('关闭')
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_DIM)
                  .onClick(() => {
                    this.feedbackText = '';
                  })
              }
              .width('100%')
              .padding({ left: 12, right: 12, top: 10, bottom: 10 })
              .backgroundColor(Theme.accentAlpha(0.16))
              .border({ width: 0.75, color: Theme.inkAlpha(0.42) })
              .borderRadius(12)
            }

            // 部分来源异常提示（保留旧结果）
            if (this.warningFeeds().length > 0) {
              Column({ space: 6 }) {
                Row({ space: 8 }) {
                  Text(`部分来源更新异常，已保留现有结果（${this.warningFeeds().length} 个）`)
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.GOLD)
                    .layoutWeight(1)
                  if (this.canFetchNow()) {
                    Text('重试嗅探')
                      .fontSize(11.5)
                      .fontColor(Theme.TEXT)
                      .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                      .backgroundColor(Theme.CARD_HI)
                      .border({ width: 0.5, color: Theme.STROKE })
                      .borderRadius(Theme.R_PILL)
                      .onClick(() => {
                        this.handleSniff();
                      })
                  }
                }
                .width('100%')

                ForEach(this.warningFeeds().slice(0, 3), (wf: ShortDramaFeed) => {
                  Text(`${wf.name}：${wf.warning}`)
                    .fontSize(11)
                    .fontColor(Theme.TEXT_DIM)
                    .lineHeight(16)
                    .width('100%')
                }, (wf: ShortDramaFeed) => `warn-${wf.id}-${wf.warning}`)
              }
              .width('100%')
              .padding(12)
              .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.12))
              .border({ width: 0.75, color: Theme.alphaOf(Theme.GOLD, 0.36) })
              .borderRadius(12)
            }

            // 有旧数据时的错误提示（保留旧列表可重试）
            if (this.errorText.length > 0 && this.state !== undefined) {
              Column({ space: 8 }) {
                Text(this.errorText)
                  .fontSize(12)
                  .fontColor(Theme.TEXT)
                  .lineHeight(17)
                  .width('100%')
                Row({ space: 8 }) {
                  Text(this.errorCanRetrySniff && this.canFetchNow() ? '重试嗅探' : '重新加载')
                    .fontSize(11.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT)
                    .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                    .backgroundColor(Theme.CARD_HI)
                    .border({ width: 0.6, color: Theme.STROKE })
                    .borderRadius(Theme.R_PILL)
                    .onClick(() => {
                      if (this.errorCanRetrySniff && this.canFetchNow()) {
                        this.handleSniff();
                      } else {
                        this.fetchState();
                      }
                    })
                  Text('关闭')
                    .fontSize(11.5)
                    .fontColor(Theme.TEXT_DIM)
                    .padding({ left: 8, right: 8, top: 5, bottom: 5 })
                    .onClick(() => {
                      this.errorText = '';
                      this.errorCanRetrySniff = false;
                    })
                }
                .width('100%')
              }
              .width('100%')
              .padding(12)
              .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
              .border({ width: 0.75, color: Theme.alphaOf(Theme.DANGER, 0.42) })
              .borderRadius(12)
            }

            // 来源管理面板：无源无剧目时直接展开引导，否则按需折叠
            if (
              (this.state !== undefined && this.state.feeds.length === 0 && this.state.items.length === 0)
              || this.sourcesOpen
            ) {
              this.SourceManagerPanel(
                this.state !== undefined && this.state.feeds.length === 0 && this.state.items.length === 0
              )
            }

            // 首次加载中
            if (this.loading && this.state === undefined) {
              Column({ space: 8 }) {
                LoadingProgress()
                  .width(28)
                  .height(28)
                  .color(Theme.ACCENT_INK)
                Text('正在读取热门短剧…')
                  .fontSize(13.5)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                Text('仅显示已同步的内容')
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_FAINT)
              }
              .width('100%')
              .padding({ top: 28, bottom: 28, left: 16, right: 16 })
              .backgroundColor(Theme.CARD)
              .borderRadius(Theme.R_CARD)
              .border({ width: 0.75, color: Theme.STROKE })
            }

            // 首次加载失败（无旧数据）
            if (!this.loading && this.state === undefined && this.errorText.length > 0) {
              Column({ space: 10 }) {
                Text('暂时无法打开热门短剧')
                  .fontSize(15)
                  .fontWeight(FontWeight.Bold)
                  .fontColor(Theme.TEXT)
                Text(this.errorText)
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                  .textAlign(TextAlign.Center)
                  .lineHeight(18)
                Text('重新加载')
                  .fontSize(12.5)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.ON_ACCENT)
                  .padding({ left: 18, right: 18, top: 8, bottom: 8 })
                  .linearGradient(Theme.ctaGradient())
                  .borderRadius(Theme.R_PILL)
                  .onClick(() => {
                    this.fetchState();
                  })
              }
              .width('100%')
              .padding(24)
              .backgroundColor(Theme.CARD)
              .borderRadius(Theme.R_CARD)
              .border({ width: 0.75, color: Theme.STROKE })
            }

            // 已配置来源但暂无剧目
            if (this.state !== undefined && this.state.feeds.length > 0 && this.state.items.length === 0) {
              Column({ space: 10 }) {
                Text('还没有拿到剧目内容')
                  .fontSize(15)
                  .fontWeight(FontWeight.Bold)
                  .fontColor(Theme.TEXT)
                Text(
                  this.canFetchNow()
                    ? '点「手动嗅探」检查更新，或添加其他来源。'
                    : '还没找到剧目。可以在「管理来源」粘贴新的列表。'
                )
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                  .textAlign(TextAlign.Center)
                  .lineHeight(18)
                Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.Center }) {
                  if (this.canFetchNow()) {
                    Text(this.busyType === 'sniff' ? '嗅探中…' : '立即手动嗅探')
                      .fontSize(12.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ON_ACCENT)
                      .padding({ left: 16, right: 16, top: 8, bottom: 8 })
                      .linearGradient(Theme.ctaGradient())
                      .borderRadius(Theme.R_PILL)
                      .opacity(this.isBusy() ? 0.45 : 1)
                      .margin({ right: 8, bottom: 6 })
                      .onClick(() => {
                        this.handleSniff();
                      })
                  }
                  Text('管理来源')
                    .fontSize(12.5)
                    .fontColor(Theme.TEXT)
                    .padding({ left: 16, right: 16, top: 8, bottom: 8 })
                    .backgroundColor(Theme.CARD_HI)
                    .border({ width: 0.75, color: Theme.STROKE })
                    .borderRadius(Theme.R_PILL)
                    .margin({ bottom: 6 })
                    .onClick(() => {
                      this.sourcesOpen = true;
                    })
                }
                .width('100%')
              }
              .width('100%')
              .padding(22)
              .backgroundColor(Theme.CARD)
              .borderRadius(Theme.R_CARD)
              .border({ width: 0.75, color: Theme.STROKE })
            }

            // 剧目列表（支持只看追更筛选）
            if (this.state !== undefined && this.state.items.length > 0) {
              if (this.visibleItems().length === 0) {
                Column({ space: 8 }) {
                  Text('还没有追更的短剧')
                    .fontSize(14)
                    .fontWeight(FontWeight.Bold)
                    .fontColor(Theme.TEXT)
                  Text('在短剧旁点「追更」，它就会排在前面。')
                    .fontSize(12)
                    .fontColor(Theme.TEXT_DIM)
                    .textAlign(TextAlign.Center)
                  Text('查看全部剧目')
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ACCENT_INK)
                    .padding({ left: 14, right: 14, top: 7, bottom: 7 })
                    .backgroundColor(Theme.accentAlpha(0.18))
                    .border({ width: 0.6, color: Theme.inkAlpha(0.42) })
                    .borderRadius(Theme.R_PILL)
                    .onClick(() => {
                      this.onlyFollowing = false;
                    })
                }
                .width('100%')
                .padding(20)
                .backgroundColor(Theme.CARD)
                .borderRadius(Theme.R_CARD)
                .border({ width: 0.75, color: Theme.STROKE })
              } else {
                ForEach(this.visibleItems(), (item: ShortDramaItem) => {
                  this.DramaCard(item)
                }, (item: ShortDramaItem) => `${item.key}-${item.following ? 1 : 0}-${item.ranked ? 1 : 0}-${item.rank}-${item.episodes.length}-${this.savedEpisodeCount(item)}-${item.poster_url}-${libraryFingerprint(item.library)}-${this.sessionEpoch}`)
              }
            }
          }
          .width('100%')
          .padding({
            left: Theme.PAGE_PAD,
            right: Theme.PAGE_PAD,
            top: 4,
            bottom: Theme.pageBottomSafe()
          })
        }
        .width('100%')
        .layoutWeight(1)
        .scrollBar(BarState.Off)
        .edgeEffect(EdgeEffect.Spring)
      }
    }
    .width('100%')
    .height('100%')
    .id(`short-drama-page-${this.themeEpoch}`)
    .backgroundColor(Theme.BG)
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
