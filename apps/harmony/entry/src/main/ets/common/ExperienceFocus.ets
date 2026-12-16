import { httpGet, httpPost, HttpError } from './Http';

const DEBOUNCE_NORMAL_MS: number = 450;
const DEBOUNCE_FAST_MS: number = 120;
const RENEW_INTERVAL_MS: number = 18000;
const FOCUS_TIMEOUT_MS: number = 6000;
const CAP_TIMEOUT_MS: number = 8000;
const CAP_CACHE_TTL_MS: number = 5000;
const MAX_VISIBLE_IDS: number = 48;
const MAX_VIEW_ID_LEN: number = 80;

/** 由 Store 单向提供的内存会话快照，禁止记录或持久化，避免与 Store 形成循环依赖。 */
export interface FocusSessionInfo {
  baseUrl: string;
  token: string;
  ready: boolean;
  loggedIn: boolean;
  accountKey: string;
}

/** `GET /api/v1/experience/capabilities?item_id=..` 归一后的能力结果。 */
export interface ExperienceCapabilities {
  story: boolean;
  cached_story_styles: string[];
  can_configure: boolean;
  loaded: boolean;
  reachable: boolean;
  forbidden: boolean;
}

interface ExperienceFocusBodyBase {
  view_id: string;
  sequence: number;
  visible_ids: number[];
  nearby_ids: number[];
  playing: boolean;
}

interface ExperienceFocusBodyActive {
  view_id: string;
  sequence: number;
  visible_ids: number[];
  nearby_ids: number[];
  active_id: number;
  playing: boolean;
}

interface DetailFocusEntry {
  key: string;
  itemId: number;
  baseSeq: number;
}

interface PlayerFocusEntry {
  key: string;
  itemId: number;
}

interface FocusSnapshot {
  visibleIds: number[];
  activeId: number;
  playing: boolean;
  signature: string;
  isEmpty: boolean;
}

interface CapCacheEntry {
  at: number;
  value: ExperienceCapabilities;
}

function normalizeItemId(raw: number): number {
  if (!Number.isFinite(raw)) {
    return 0;
  }
  const id: number = Math.trunc(raw);
  return id > 0 ? id : 0;
}

function randomBase36(): string {
  const n: number = Math.floor(Math.random() * 2147483647);
  return n.toString(36);
}

function generateViewId(): string {
  const ts: string = Date.now().toString(36);
  const raw: string = `hm-${ts}-${randomBase36()}-${randomBase36()}`;
  return raw.length <= MAX_VIEW_ID_LEN ? raw : raw.substring(0, MAX_VIEW_ID_LEN);
}

function isHttpUrl(url: string): boolean {
  return url.startsWith('http://') || url.startsWith('https://');
}

function cloneCapabilities(src: ExperienceCapabilities): ExperienceCapabilities {
  return {
    story: src.story,
    cached_story_styles: src.cached_story_styles.slice(),
    can_configure: src.can_configure,
    loaded: src.loaded,
    reachable: src.reachable,
    forbidden: src.forbidden
  };
}

export function emptyExperienceCapabilities(loaded: boolean = false, reachable: boolean = false,
  forbidden: boolean = false): ExperienceCapabilities {
  return {
    story: false,
    cached_story_styles: [],
    can_configure: false,
    loaded: loaded,
    reachable: reachable,
    forbidden: forbidden
  };
}

export function canShowStoryEntry(cap: ExperienceCapabilities): boolean {
  return cap.story || cap.cached_story_styles.length > 0;
}

class ExperienceFocusService {
  private sessionProvider: (() => FocusSessionInfo) | undefined = undefined;
  private boundAccountKey: string = '';
  private boundBaseUrl: string = '';
  private viewId: string = '';
  private inBackground: boolean = false;

  private cardSeq: number = 0;
  private scopeSeq: number = 0;
  private focusSeq: number = 0;
  private heroVisible: Map<string, number> = new Map<string, number>();
  private cardVisible: Map<string, number> = new Map<string, number>();
  private cardOrder: Map<string, number> = new Map<string, number>();
  private detailStack: DetailFocusEntry[] = [];
  private playerStack: PlayerFocusEntry[] = [];

  private debounceTimer: number = -1;
  private renewTimer: number = -1;
  private pendingUrgent: boolean = false;
  private inFlight: boolean = false;
  private dirtyWhileInFlight: boolean = false;
  private dirtyUrgent: boolean = false;
  private requestEpoch: number = 0;

  private lastSentSignature: string = '';
  private hasActiveRemoteFocus: boolean = false;
  private unsupportedBaseUrl: string = '';

  private capCache: Map<string, CapCacheEntry> = new Map<string, CapCacheEntry>();
  private capInFlight: Map<string, Promise<ExperienceCapabilities>> =
    new Map<string, Promise<ExperienceCapabilities>>();

  bindSessionProvider(provider: () => FocusSessionInfo): void {
    this.sessionProvider = provider;
  }

  getSessionInfo(): FocusSessionInfo {
    if (this.sessionProvider === undefined) {
      return {
        baseUrl: '',
        token: '',
        ready: false,
        loggedIn: false,
        accountKey: ''
      };
    }
    return this.sessionProvider();
  }

  nextCardKey(): string {
    this.cardSeq += 1;
    const key: string = `pc-${this.cardSeq}`;
    this.cardOrder.set(key, this.cardSeq);
    return key;
  }

  currentCardSeq(): number {
    return this.cardSeq;
  }

  nextScopeKey(prefix: string): string {
    this.scopeSeq += 1;
    return `${prefix}-${this.scopeSeq}`;
  }

  private nextFocusSeq(): number {
    this.focusSeq += 1;
    return this.focusSeq;
  }

  private isSessionSwitched(info: FocusSessionInfo): boolean {
    if (this.boundAccountKey.length > 0 && this.boundAccountKey !== info.accountKey) {
      return true;
    }
    if (this.boundBaseUrl.length > 0 && this.boundBaseUrl !== info.baseUrl) {
      return true;
    }
    return false;
  }

  private ensureCurrentAccount(): void {
    const info: FocusSessionInfo = this.getSessionInfo();
    if (this.isSessionSwitched(info)) {
      this.resetSession();
    }
    // Bind before debounce; a session may change before the first request starts.
    if (info.loggedIn) {
      this.boundAccountKey = info.accountKey;
      this.boundBaseUrl = info.baseUrl;
    }
  }

  setHomeHero(key: string, rawItemId: number, visible: boolean): void {
    if (key.length === 0) {
      return;
    }
    this.ensureCurrentAccount();
    const itemId: number = normalizeItemId(rawItemId);
    if (visible && itemId > 0) {
      const prev: number | undefined = this.heroVisible.get(key);
      if (prev === itemId) {
        return;
      }
      this.heroVisible.set(key, itemId);
      this.schedule(false);
    } else if (this.heroVisible.has(key)) {
      this.heroVisible.delete(key);
      this.schedule(false);
    }
  }

  removeHomeHero(key: string): void {
    if (key.length === 0) {
      return;
    }
    if (this.heroVisible.has(key)) {
      this.heroVisible.delete(key);
      this.schedule(false);
    }
  }

  setCardVisible(cardKey: string, rawItemId: number, visible: boolean): void {
    if (cardKey.length === 0) {
      return;
    }
    this.ensureCurrentAccount();
    const itemId: number = normalizeItemId(rawItemId);
    if (visible && itemId > 0) {
      if (!this.cardOrder.has(cardKey)) {
        this.cardSeq += 1;
        this.cardOrder.set(cardKey, this.cardSeq);
      }
      const prev: number | undefined = this.cardVisible.get(cardKey);
      if (prev === itemId) {
        return;
      }
      this.cardVisible.set(cardKey, itemId);
      this.schedule(false);
    } else if (this.cardVisible.has(cardKey)) {
      this.cardVisible.delete(cardKey);
      this.schedule(false);
    }
  }

  removeCard(cardKey: string): void {
    if (cardKey.length === 0) {
      return;
    }
    this.cardOrder.delete(cardKey);
    if (this.cardVisible.has(cardKey)) {
      this.cardVisible.delete(cardKey);
      this.schedule(false);
    }
  }

  setDetailActive(key: string, rawItemId: number, baseSeq: number): void {
    if (key.length === 0) {
      return;
    }
    this.ensureCurrentAccount();
    const itemId: number = normalizeItemId(rawItemId);
    if (itemId <= 0) {
      this.clearDetailActive(key);
      return;
    }
    let idx: number = -1;
    for (let i = 0; i < this.detailStack.length; i++) {
      if (this.detailStack[i].key === key) {
        idx = i;
        break;
      }
    }
    if (idx === this.detailStack.length - 1 && idx >= 0) {
      const top: DetailFocusEntry = this.detailStack[idx];
      if (top.itemId === itemId && top.baseSeq === baseSeq) {
        return;
      }
    }
    if (idx >= 0) {
      this.detailStack.splice(idx, 1);
    }
    const entry: DetailFocusEntry = { key: key, itemId: itemId, baseSeq: baseSeq };
    this.detailStack.push(entry);
    this.schedule(true);
  }

  clearDetailActive(key: string): void {
    if (key.length === 0) {
      return;
    }
    let removed: boolean = false;
    for (let i = this.detailStack.length - 1; i >= 0; i--) {
      if (this.detailStack[i].key === key) {
        this.detailStack.splice(i, 1);
        removed = true;
      }
    }
    if (removed) {
      this.schedule(true);
    }
  }

  enterPlayer(key: string, rawItemId: number): void {
    if (key.length === 0) {
      return;
    }
    this.ensureCurrentAccount();
    const itemId: number = normalizeItemId(rawItemId);
    let idx: number = -1;
    for (let i = 0; i < this.playerStack.length; i++) {
      if (this.playerStack[i].key === key) {
        idx = i;
        break;
      }
    }
    if (idx === this.playerStack.length - 1 && idx >= 0 && this.playerStack[idx].itemId === itemId) {
      return;
    }
    if (idx >= 0) {
      this.playerStack.splice(idx, 1);
    }
    const entry: PlayerFocusEntry = { key: key, itemId: itemId };
    this.playerStack.push(entry);
    this.schedule(true);
  }

  leavePlayer(key: string): void {
    if (key.length === 0) {
      return;
    }
    let removed: boolean = false;
    for (let i = this.playerStack.length - 1; i >= 0; i--) {
      if (this.playerStack[i].key === key) {
        this.playerStack.splice(i, 1);
        removed = true;
      }
    }
    if (removed) {
      this.schedule(true);
    }
  }

  onBackground(): void {
    const wasInBackground: boolean = this.inBackground;
    const shouldClearRemote: boolean = !wasInBackground && (this.hasActiveRemoteFocus || this.inFlight);
    const targetViewId: string = this.viewId;
    const targetAccountKey: string = this.boundAccountKey;
    const targetBaseUrl: string = this.boundBaseUrl;

    this.inBackground = true;

    const info: FocusSessionInfo = this.getSessionInfo();
    if (this.isSessionSwitched(info)) {
      this.resetSession();
      return;
    }

    this.hasActiveRemoteFocus = false;
    this.clearFocusAndTimers(false);

    if (!shouldClearRemote || targetViewId.length === 0) {
      return;
    }
    if (!info.loggedIn || !isHttpUrl(info.baseUrl)) {
      return;
    }
    if (this.unsupportedBaseUrl === info.baseUrl) {
      return;
    }
    if (targetAccountKey !== info.accountKey || targetBaseUrl !== info.baseUrl) {
      return;
    }
    this.postBackgroundClear(info, targetViewId);
  }

  onForeground(): void {
    this.inBackground = false;
    this.onSessionReady();
  }

  /** 切账号/清登录时彻底清空旧焦点、定时器和能力缓存。 */
  resetSession(): void {
    this.boundAccountKey = '';
    this.boundBaseUrl = '';
    this.unsupportedBaseUrl = '';
    this.capCache.clear();
    this.capInFlight.clear();
    this.clearFocusAndTimers(true);
  }

  /** 保存设置或切换链路时同步检测账号变化或登出状态。 */
  syncSession(): void {
    const info: FocusSessionInfo = this.getSessionInfo();
    if (!info.loggedIn) {
      if (this.boundAccountKey.length > 0 || this.boundBaseUrl.length > 0 || this.viewId.length > 0
        || this.hasActiveRemoteFocus || this.debounceTimer >= 0 || this.renewTimer >= 0) {
        this.resetSession();
      }
      return;
    }
    if (this.isSessionSwitched(info)) {
      this.resetSession();
      return;
    }
    if (this.unsupportedBaseUrl.length > 0 && this.unsupportedBaseUrl !== info.baseUrl) {
      this.unsupportedBaseUrl = '';
    }
  }

  /** 服务端登录配置就绪后，若首屏已有真实可见卡片则触发一次合并上报。 */
  onSessionReady(): void {
    this.syncSession();
    const info: FocusSessionInfo = this.getSessionInfo();
    if (!info.loggedIn || this.inBackground) {
      return;
    }
    const snap: FocusSnapshot = this.buildSnapshot();
    if ((!snap.isEmpty || this.hasActiveRemoteFocus) && snap.signature !== this.lastSentSignature) {
      this.schedule(snap.playing || snap.activeId > 0);
    }
  }

  private clearFocusAndTimers(clearAllState: boolean): void {
    this.requestEpoch += 1;
    this.clearDebounceTimer();
    this.clearRenewTimer();
    this.pendingUrgent = false;
    this.dirtyWhileInFlight = false;
    this.dirtyUrgent = false;
    this.inFlight = false;
    this.lastSentSignature = '';
    if (!clearAllState) {
      // A mounted sheet or player may not emit a fresh visibility callback after resume.
      // Preserve that screen and its view id, but never keep a timer alive in the background.
      this.capInFlight.clear();
      return;
    }
    this.viewId = '';
    this.hasActiveRemoteFocus = false;
    this.heroVisible.clear();
    this.cardVisible.clear();
    this.cardOrder.clear();
    this.detailStack = [];
    this.playerStack = [];
  }

  private clearDebounceTimer(): void {
    if (this.debounceTimer >= 0) {
      clearTimeout(this.debounceTimer);
      this.debounceTimer = -1;
    }
  }

  private clearRenewTimer(): void {
    if (this.renewTimer >= 0) {
      clearTimeout(this.renewTimer);
      this.renewTimer = -1;
    }
  }

  private ensureViewId(accountKey: string, baseUrl: string): string {
    if ((this.boundAccountKey.length > 0 && this.boundAccountKey !== accountKey) ||
      (this.boundBaseUrl.length > 0 && this.boundBaseUrl !== baseUrl)) {
      this.viewId = '';
      this.lastSentSignature = '';
      this.hasActiveRemoteFocus = false;
    }
    this.boundAccountKey = accountKey;
    this.boundBaseUrl = baseUrl;
    if (this.viewId.length === 0) {
      this.viewId = generateViewId();
    }
    return this.viewId;
  }

  private postBackgroundClear(info: FocusSessionInfo, viewId: string): void {
    const reqBaseUrl: string = info.baseUrl;
    const payload: ExperienceFocusBodyBase = {
      view_id: viewId,
      sequence: this.nextFocusSeq(),
      visible_ids: [],
      nearby_ids: [],
      playing: false
    };
    // An old background clear must never disable the next foreground session.
    try {
      httpPost(`${reqBaseUrl}/api/v1/experience/focus`, info.token, JSON.stringify(payload), FOCUS_TIMEOUT_MS)
        .catch((_err: Object) => {
          // The server will also expire this lease on its own.
        });
    } catch (_e) {
      // A failed background hint cannot interfere with leaving the app.
    }
  }

  private buildSnapshot(): FocusSnapshot {
    const visibleIds: number[] = [];
    const seen: Set<number> = new Set<number>();

    if (this.playerStack.length > 0) {
      const topPlay: PlayerFocusEntry = this.playerStack[this.playerStack.length - 1];
      let activeId: number = topPlay.itemId;
      if (activeId <= 0 && this.detailStack.length > 0) {
        activeId = this.detailStack[this.detailStack.length - 1].itemId;
      }
      const sig: string = `1|${activeId}|`;
      return {
        visibleIds: [],
        activeId: activeId,
        playing: true,
        signature: sig,
        isEmpty: false
      };
    }

    if (this.detailStack.length > 0) {
      const topDetail: DetailFocusEntry = this.detailStack[this.detailStack.length - 1];
      const activeId: number = topDetail.itemId;
      const baseSeq: number = topDetail.baseSeq;
      this.cardVisible.forEach((id: number, key: string) => {
        if (visibleIds.length >= MAX_VISIBLE_IDS) {
          return;
        }
        const order: number | undefined = this.cardOrder.get(key);
        if (order !== undefined && order > baseSeq && id > 0 && id !== activeId && !seen.has(id)) {
          seen.add(id);
          visibleIds.push(id);
        }
      });
      const sig: string = `0|${activeId}|${visibleIds.join(',')}`;
      return {
        visibleIds: visibleIds,
        activeId: activeId,
        playing: false,
        signature: sig,
        isEmpty: activeId <= 0 && visibleIds.length === 0
      };
    }

    // 首页优先：先放实际屏内 Hero，再放实际屏内 PosterCard，去重且最多 48 个
    this.heroVisible.forEach((id: number) => {
      if (visibleIds.length >= MAX_VISIBLE_IDS) {
        return;
      }
      if (id > 0 && !seen.has(id)) {
        seen.add(id);
        visibleIds.push(id);
      }
    });
    this.cardVisible.forEach((id: number) => {
      if (visibleIds.length >= MAX_VISIBLE_IDS) {
        return;
      }
      if (id > 0 && !seen.has(id)) {
        seen.add(id);
        visibleIds.push(id);
      }
    });
    const sig: string = `0|0|${visibleIds.join(',')}`;
    return {
      visibleIds: visibleIds,
      activeId: 0,
      playing: false,
      signature: sig,
      isEmpty: visibleIds.length === 0
    };
  }

  private schedule(urgent: boolean): void {
    if (this.inBackground) {
      return;
    }
    const info: FocusSessionInfo = this.getSessionInfo();
    if (!info.loggedIn || !isHttpUrl(info.baseUrl)) {
      return;
    }
    if (this.isSessionSwitched(info)) {
      this.resetSession();
      return;
    }
    if (this.unsupportedBaseUrl === info.baseUrl) {
      return;
    }

    const snap: FocusSnapshot = this.buildSnapshot();
    if (snap.isEmpty && !this.hasActiveRemoteFocus && !this.inFlight) {
      this.clearDebounceTimer();
      this.clearRenewTimer();
      return;
    }
    if (snap.signature === this.lastSentSignature && !this.inFlight) {
      this.clearDebounceTimer();
      if (!snap.isEmpty && this.renewTimer < 0) {
        this.scheduleRenew(this.requestEpoch);
      }
      return;
    }

    if (this.inFlight) {
      this.dirtyWhileInFlight = true;
      if (urgent) {
        this.dirtyUrgent = true;
      }
      return;
    }

    if (this.debounceTimer >= 0 && this.pendingUrgent && !urgent) {
      // 已有更快的 120ms 播放/详情上报在等待，不被 450ms 普通滚动延后
      return;
    }

    this.clearDebounceTimer();
    this.pendingUrgent = urgent;
    const delayMs: number = urgent ? DEBOUNCE_FAST_MS : DEBOUNCE_NORMAL_MS;
    const schedEpoch: number = this.requestEpoch;
    this.debounceTimer = setTimeout(() => {
      this.debounceTimer = -1;
      this.pendingUrgent = false;
      if (schedEpoch !== this.requestEpoch) {
        return;
      }
      this.flushNow(false);
    }, delayMs);
  }

  private scheduleRenew(expectedEpoch: number): void {
    this.clearRenewTimer();
    if (this.inBackground || expectedEpoch !== this.requestEpoch) {
      return;
    }
    this.renewTimer = setTimeout(() => {
      this.renewTimer = -1;
      if (this.inBackground || expectedEpoch !== this.requestEpoch) {
        return;
      }
      this.flushNow(true);
    }, RENEW_INTERVAL_MS);
  }

  private flushNow(isRenew: boolean): void {
    if (this.inBackground || this.inFlight) {
      return;
    }
    const info: FocusSessionInfo = this.getSessionInfo();
    if (!info.loggedIn || !isHttpUrl(info.baseUrl)) {
      this.clearRenewTimer();
      return;
    }
    if (this.isSessionSwitched(info)) {
      this.resetSession();
      return;
    }
    if (this.unsupportedBaseUrl === info.baseUrl) {
      this.clearRenewTimer();
      return;
    }

    const snap: FocusSnapshot = this.buildSnapshot();
    if (snap.isEmpty) {
      if (isRenew || !this.hasActiveRemoteFocus) {
        this.clearRenewTimer();
        return;
      }
    } else if (!isRenew && snap.signature === this.lastSentSignature) {
      return;
    }

    const vid: string = this.ensureViewId(info.accountKey, info.baseUrl);
    const seq: number = this.nextFocusSeq();
    const nearby: number[] = [];
    let bodyStr: string = '';
    if (snap.activeId > 0) {
      const payload: ExperienceFocusBodyActive = {
        view_id: vid,
        sequence: seq,
        visible_ids: snap.visibleIds,
        nearby_ids: nearby,
        active_id: snap.activeId,
        playing: snap.playing
      };
      bodyStr = JSON.stringify(payload);
    } else {
      const payload: ExperienceFocusBodyBase = {
        view_id: vid,
        sequence: seq,
        visible_ids: snap.visibleIds,
        nearby_ids: nearby,
        playing: snap.playing
      };
      bodyStr = JSON.stringify(payload);
    }

    const reqEpoch: number = this.requestEpoch;
    const reqAccountKey: string = info.accountKey;
    const reqBaseUrl: string = info.baseUrl;
    const reqSig: string = snap.signature;
    const reqEmpty: boolean = snap.isEmpty;

    this.clearRenewTimer();
    this.inFlight = true;
    this.dirtyWhileInFlight = false;
    this.dirtyUrgent = false;

    httpPost(`${reqBaseUrl}/api/v1/experience/focus`, info.token, bodyStr, FOCUS_TIMEOUT_MS)
      .then(() => {
        if (this.inBackground || reqEpoch !== this.requestEpoch) {
          return;
        }
        this.inFlight = false;
        const cur: FocusSessionInfo = this.getSessionInfo();
        if (!cur.loggedIn || cur.accountKey !== reqAccountKey) {
          return;
        }
        this.lastSentSignature = reqSig;
        this.hasActiveRemoteFocus = !reqEmpty;
        if (this.dirtyWhileInFlight) {
          const nextUrgent: boolean = this.dirtyUrgent;
          this.dirtyWhileInFlight = false;
          this.dirtyUrgent = false;
          this.schedule(nextUrgent);
          return;
        }
        if (!reqEmpty) {
          this.scheduleRenew(reqEpoch);
        }
      })
      .catch((err: Object) => {
        if (this.inBackground || reqEpoch !== this.requestEpoch) {
          return;
        }
        this.inFlight = false;
        const cur: FocusSessionInfo = this.getSessionInfo();
        if (!cur.loggedIn || cur.accountKey !== reqAccountKey) {
          return;
        }
        if (err instanceof HttpError) {
          if (err.code === 404 || err.code === 405 || err.code === 501) {
            this.unsupportedBaseUrl = reqBaseUrl;
            this.clearDebounceTimer();
            this.clearRenewTimer();
            return;
          }
          if (err.code === 401 || err.code === 403) {
            this.clearRenewTimer();
            return;
          }
        }
        // 断网或服务端短暂异常静默容忍：若有新变更按防抖重算，否则仅非空焦点在 18 秒后轻重试
        if (this.dirtyWhileInFlight) {
          const nextUrgent: boolean = this.dirtyUrgent;
          this.dirtyWhileInFlight = false;
          this.dirtyUrgent = false;
          this.schedule(nextUrgent);
        } else if (!reqEmpty) {
          this.scheduleRenew(reqEpoch);
        }
      });
  }

  invalidateCapabilities(rawItemId: number): void {
    const itemId: number = normalizeItemId(rawItemId);
    if (itemId <= 0) {
      this.capCache.clear();
      this.capInFlight.clear();
      return;
    }
    const suffix: string = `|${itemId}`;
    const dropKeys: string[] = [];
    this.capCache.forEach((_entry: CapCacheEntry, k: string) => {
      if (k.endsWith(suffix)) {
        dropKeys.push(k);
      }
    });
    this.capInFlight.forEach((_task: Promise<ExperienceCapabilities>, k: string) => {
      if (k.endsWith(suffix)) {
        dropKeys.push(k);
      }
    });
    for (let i = 0; i < dropKeys.length; i++) {
      this.capCache.delete(dropKeys[i]);
      this.capInFlight.delete(dropKeys[i]);
    }
  }

  async fetchCapabilities(rawItemId: number, force: boolean = false): Promise<ExperienceCapabilities> {
    const itemId: number = normalizeItemId(rawItemId);
    if (itemId <= 0) {
      return emptyExperienceCapabilities(true, false, false);
    }
    const info: FocusSessionInfo = this.getSessionInfo();
    if (!info.ready || !info.loggedIn || !isHttpUrl(info.baseUrl)) {
      return emptyExperienceCapabilities(true, false, false);
    }
    this.ensureCurrentAccount();
    const cacheKey: string = `${info.accountKey}|${info.baseUrl}|${itemId}`;
    if (!force) {
      const hit: CapCacheEntry | undefined = this.capCache.get(cacheKey);
      if (hit !== undefined && Date.now() - hit.at < CAP_CACHE_TTL_MS) {
        return cloneCapabilities(hit.value);
      }
      const pending: Promise<ExperienceCapabilities> | undefined = this.capInFlight.get(cacheKey);
      if (pending !== undefined) {
        const res: ExperienceCapabilities = await pending;
        const active: CapCacheEntry | undefined = this.capCache.get(cacheKey);
        if (this.capInFlight.get(cacheKey) !== pending && (active === undefined || active.value !== res)) {
          return emptyExperienceCapabilities(true, false, false);
        }
        return cloneCapabilities(res);
      }
    }

    const reqEpoch: number = this.requestEpoch;
    const reqAccountKey: string = info.accountKey;
    const reqBaseUrl: string = info.baseUrl;
    const reqToken: string = info.token;

    const task: Promise<ExperienceCapabilities> = (async (): Promise<ExperienceCapabilities> => {
      try {
        const url: string = `${reqBaseUrl}/api/v1/experience/capabilities?item_id=${itemId}`;
        const text: string = await httpGet(url, reqToken, CAP_TIMEOUT_MS);
        const parsed: ExperienceCapabilities = parseCapabilitiesJson(text);
        const current: FocusSessionInfo = this.getSessionInfo();
        if (reqEpoch !== this.requestEpoch || current.accountKey !== reqAccountKey ||
          !current.loggedIn || current.baseUrl !== reqBaseUrl) {
          return emptyExperienceCapabilities(true, false, false);
        }
        return parsed;
      } catch (err) {
        if (err instanceof HttpError) {
          if (err.code === 401 || err.code === 403) {
            return emptyExperienceCapabilities(true, true, true);
          }
        }
        return emptyExperienceCapabilities(true, false, false);
      }
    })();

    this.capInFlight.set(cacheKey, task);
    try {
      const out: ExperienceCapabilities = await task;
      if (this.capInFlight.get(cacheKey) !== task) {
        return emptyExperienceCapabilities(true, false, false);
      }
      if (out.reachable) {
        const entry: CapCacheEntry = { at: Date.now(), value: out };
        this.capCache.set(cacheKey, entry);
      }
      return cloneCapabilities(out);
    } finally {
      if (this.capInFlight.get(cacheKey) === task) {
        this.capInFlight.delete(cacheKey);
      }
    }
  }
}

function parseCapabilitiesJson(text: string): ExperienceCapabilities {
  try {
    const raw: Record<string, Object> = JSON.parse(text) as Record<string, Object>;
    if (raw === undefined || raw === null) {
      return emptyExperienceCapabilities(true, false, false);
    }
    const story: boolean = raw['story'] === true;
    const canConfigure: boolean = raw['can_configure'] === true;
    const cachedStyles: string[] = [];
    const stylesRaw: Object | undefined = raw['cached_story_styles'];
    if (Array.isArray(stylesRaw)) {
      const list: Object[] = stylesRaw as Object[];
      for (let i = 0; i < list.length; i++) {
        if (typeof list[i] === 'string') {
          const s: string = (list[i] as string).trim();
          if (s.length > 0 && cachedStyles.indexOf(s) < 0) {
            cachedStyles.push(s);
          }
        }
      }
    }
    return {
      story: story,
      cached_story_styles: cachedStyles,
      can_configure: canConfigure,
      loaded: true,
      reachable: true,
      forbidden: false
    };
  } catch (_e) {
    return emptyExperienceCapabilities(true, false, false);
  }
}

export const ExperienceFocus: ExperienceFocusService = new ExperienceFocusService();

export async function fetchExperienceCapabilities(itemId: number,
  force: boolean = false): Promise<ExperienceCapabilities> {
  return ExperienceFocus.fetchCapabilities(itemId, force);
}

export function invalidateExperienceCapabilities(itemId: number = 0): void {
  ExperienceFocus.invalidateCapabilities(itemId);
}
