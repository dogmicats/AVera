import { preferences } from '@kit.ArkData';
import { util } from '@kit.ArkTS';
import { bindPageSession, pageSession } from './PageCache';
import { common } from '@kit.AbilityKit';
import { BusinessError } from '@kit.BasicServicesKit';
import { HttpError, httpDelete, httpGet, httpPut, probe } from './Http';
import { Downloader } from './Downloader';
import { ClientConfig, ItemDetail, LibraryInfo, StreamItem, StreamList } from './Types';
import { AppConfig } from './AppConfig';
import { imgCacheRouteChanged, imgCacheUrl } from './ImgCache';
import { SecureVault } from './SecureVault';
import { safeStreams } from './Safe';
import { DiscoveredServer, healLanUrlByServerId } from './LanDiscovery';
import { ExperienceFocus, FocusSessionInfo } from './ExperienceFocus';
import { Tonight } from './Tonight';

export interface StoreUserMe {
  user_id: number;
  username: string;
  display_name: string;
  avatar_url: string;
  role: string;
  can_download: boolean;
  can_use_ai: boolean;
  ai_daily_budget_usd: number | null;
  can_cast: boolean;
  can_edit_meta: boolean;
  max_concurrent_sessions: number;
  allowed_library_ids: string[] | null;
  local_scope?: string;
}

const KEY_SERVER_ID: string = 'avera_server_id';
const KEY_PAGE_SESSION: string = 'avera_page_session';
const KEY_OFFLINE_SCOPE: string = 'avera_offline_scope';

const PREF_NAME: string = 'amane_pref';
const KEY_LAN_AMANE: string = 'amane_base';
const KEY_LAN_USER: string = 'user_base';
const KEY_WAN: string = 'wan_base';
const KEY_WAN_USER: string = 'wan_user_base';
const KEY_TOKEN_LEGACY: string = 'api_token';
const KEY_LEGACY: string = 'server_url';
const KEY_MODE: string = 'net_mode';
const KEY_GACHA_COUNT: string = 'gacha_count';
const KEY_GACHA_AUTO: string = 'gacha_auto';

export const DEFAULT_AMANE: string = AppConfig.DEFAULT_AMANE;
export const DEFAULT_USER: string = AppConfig.DEFAULT_USER;
export const DEFAULT_TOKEN: string = AppConfig.DEFAULT_TOKEN;
export const DEFAULT_WAN_AMANE: string = AppConfig.DEFAULT_WAN;

export const MODE_AUTO: string = 'auto';
export const MODE_LAN: string = 'lan';
export const MODE_WAN: string = 'wan';

/** 10 小时内复用已签发的 HMAC 播放 URL（服务端签名有效期 12 小时）。 */
const SIGNED_URL_TTL_MS: number = 10 * 3600 * 1000;

interface SignedUrlEntry {
  url: string;
  at: number;
  scope: string;
}

/** 播放任务绑定的无密会话快照：用于识别换号/登出/切服务器，绝不包含原始凭据。 */
export interface AccountSession {
  accountEpoch: number;
  serverId: string;
  userId: number;
  username: string;
  tokenHash: string;
  lanBase: string;
  wanBase: string;
}

interface StartupFavorites {
  text: string;
  failure?: HttpError;
}

function tokenFingerprint(raw: string): string {
  if (raw.length === 0) {
    return '';
  }
  let h: number = 5381;
  for (let i = 0; i < raw.length; i++) {
    h = (((h << 5) + h) + raw.charCodeAt(i)) | 0;
  }
  return `${raw.length}:${(h >>> 0).toString(16)}`;
}

function encodeScopeSegment(prefix: string, raw: string): string {
  return `${prefix}_${encodeURIComponent(raw).replace(/_/g, '%5F').replace(/\./g, '%2E').replace(/\*/g, '%2A').replace(/%/g, '_')}`;
}

export function trimBase(raw: string): string {
  let url: string = raw.trim();
  while (url.endsWith('/')) {
    url = url.substring(0, url.length - 1);
  }
  return url;
}

export function normalizeBase(raw: string, scheme: string): string {
  let url: string = raw.trim();
  if (url.length === 0) {
    return '';
  }
  if (!url.startsWith('http://') && !url.startsWith('https://')) {
    url = `${scheme}://${url}`;
  }
  return trimBase(url);
}

/**
 * 全局状态：服务器地址、HUKS 托管凭据、短期 HMAC 签名流/图 URL、收藏集合。
 *
 * 安全红线：
 * - 严禁任何 URL 拼接 `?token=`；
 * - API Bearer Token 仅经 HUKS 硬件钥匙串 AES-256-GCM 加密落盘，绝不落明文。
 */
export class Store {
  static I: Store = new Store();

  lanAmane: string = DEFAULT_AMANE;
  lanUser: string = DEFAULT_USER;
  wanAmane: string = DEFAULT_WAN_AMANE;
  wanUser: string = '';
  serverId: string = '';
  me: StoreUserMe | undefined = undefined;

  amane: string = DEFAULT_AMANE;
  user: string = DEFAULT_USER;
  token: string = DEFAULT_TOKEN;
  imageToken: string = '';
  playbackSource: string = 'avera.local';
  cacheDir: string = '';
  libraries: LibraryInfo[] = [];
  favIds: Set<number> = new Set<number>();
  facetDirty: boolean = false;
  private personalTagChange: number = 0;

  notePersonalTagChange(): void {
    this.personalTagChange++;
    AppStorage.setOrCreate('averaPersonalTagChange', this.personalTagChange);
  }

  itemRemoved: boolean = false;
  coverDirty: boolean = false;
  private detailCache: Map<number, ItemDetail> = new Map<number, ItemDetail>();
  private signedPlayUrls: Map<string, SignedUrlEntry> = new Map<string, SignedUrlEntry>();
  private sessionEpoch: number = 1;
  private accountEpoch: number = 1;
  private meServerKey: string = '';
  private lastOfflineScope: string = '';
  private vaultPromise: Promise<void> | undefined = undefined;
  mode: string = MODE_AUTO;
  ready: boolean = false;
  onWan: boolean = false;
  gachaCount: number = 10;
  gachaAuto: boolean = false;

  private store: preferences.Preferences | undefined = undefined;

  constructor() {
    ExperienceFocus.bindSessionProvider((): FocusSessionInfo => this.focusSessionInfo());
  }

  private focusSessionInfo(): FocusSessionInfo {
    const uid: number = this.me !== undefined ? this.me.user_id : 0;
    const uname: string = this.me !== undefined ? this.me.username : '';
    const tokHash: string = tokenFingerprint(this.token);
    const hasBase: boolean = this.user.startsWith('http://') || this.user.startsWith('https://');
    const accountKey: string = `${this.accountEpoch}|${this.serverId}|${uid}|${uname}|${tokHash}`;
    return {
      baseUrl: hasBase ? this.user : '',
      token: this.token,
      ready: this.ready && hasBase,
      loggedIn: this.ready && hasBase && this.token.trim().length > 0,
      accountKey: accountKey
    };
  }

  configured(): boolean {
    return this.lanUser.length > 0 || this.lanAmane.length > 0 || this.wanAmane.length > 0 || this.wanUser.length > 0;
  }

  init(context: common.UIAbilityContext): void {
    this.cacheDir = context.cacheDir;
    try {
      this.store = preferences.getPreferencesSync(context, { name: PREF_NAME });
      bindPageSession(this.prefString(KEY_PAGE_SESSION, ''));
      const legacy: string = this.store.getSync(KEY_LEGACY, DEFAULT_AMANE) as string;
      this.lanAmane = trimBase(this.store.getSync(KEY_LAN_AMANE, legacy) as string);
      this.lanUser = trimBase(this.store.getSync(KEY_LAN_USER, DEFAULT_USER) as string);
      // AVera 单端口统一：若只填了一个局域网地址，另一端自动复用
      if (this.lanUser.length === 0 && this.lanAmane.length > 0) {
        this.lanUser = this.lanAmane;
      } else if (this.lanAmane.length === 0 && this.lanUser.length > 0) {
        this.lanAmane = this.lanUser;
      }
      this.wanAmane = trimBase(this.store.getSync(KEY_WAN, DEFAULT_WAN_AMANE) as string);
      this.wanUser = trimBase(this.store.getSync(KEY_WAN_USER, '') as string);
      this.serverId = (this.store.getSync(KEY_SERVER_ID, '') as string).trim();
      const legacyTok: string = this.store.getSync(KEY_TOKEN_LEGACY, DEFAULT_TOKEN) as string;
      if (this.token.length === 0 && legacyTok.length > 0) {
        this.token = legacyTok;
      }
      this.mode = this.store.getSync(KEY_MODE, MODE_AUTO) as string;
      const gc: number = Number(this.store.getSync(KEY_GACHA_COUNT, 10) as number);
      this.gachaCount = gc >= 4 && gc <= 24 ? Math.trunc(gc) : 10;
      this.gachaAuto = this.store.getSync(KEY_GACHA_AUTO, false) as boolean;
    } catch (error) {
      const err = error as BusinessError;
      console.error(`[avera] read prefs: ${err.code} ${err.message}`);
    }
    this.useLan();
    this.vaultPromise = this.hydrateTokenFromVault();
  }

  private async hydrateTokenFromVault(): Promise<void> {
    const loaded: string = await SecureVault.loadToken(this.store, KEY_TOKEN_LEGACY);
    if (loaded.length > 0 && this.token.length === 0) {
      this.token = loaded;
      Downloader.syncScope();
    }
  }

  /** 确保 HUKS 钥匙串中的 Token 已解密就绪（Index 启动 resolve 前调用）。 */
  async ensureVaultReady(): Promise<void> {
    if (this.vaultPromise !== undefined) {
      await this.vaultPromise;
    }
  }

  /** 异步保存全部连接配置并等待 HUKS 加密落盘完成，避免跳转首页竞态。 */
  async saveAsync(): Promise<void> {
    if (this.store === undefined) {
      return;
    }
    try {
      if (this.lanUser.length === 0 && this.lanAmane.length > 0) {
        this.lanUser = this.lanAmane;
      } else if (this.lanAmane.length === 0 && this.lanUser.length > 0) {
        this.lanAmane = this.lanUser;
      }
      this.store.putSync(KEY_LAN_AMANE, this.lanAmane);
      this.store.putSync(KEY_LAN_USER, this.lanUser);
      this.store.putSync(KEY_WAN, this.wanAmane);
      this.store.putSync(KEY_WAN_USER, this.wanUser);
      this.store.putSync(KEY_SERVER_ID, this.serverId);
      this.store.putSync(KEY_MODE, this.mode);
      this.store.putSync(KEY_GACHA_COUNT, this.gachaCount);
      this.store.putSync(KEY_GACHA_AUTO, this.gachaAuto);
      await this.store.flush();
      await SecureVault.saveToken(this.store, this.token, KEY_TOKEN_LEGACY);
      this.sessionEpoch++;
      this.signedPlayUrls.clear();
      ExperienceFocus.syncSession();
      Downloader.syncScope();
    } catch (error) {
      const err = error as BusinessError;
      console.error(`[avera] saveAsync prefs: ${err.code}`);
    }
  }

  save(): void {
    if (this.store === undefined) {
      return;
    }
    try {
      if (this.lanUser.length === 0 && this.lanAmane.length > 0) {
        this.lanUser = this.lanAmane;
      } else if (this.lanAmane.length === 0 && this.lanUser.length > 0) {
        this.lanAmane = this.lanUser;
      }
      this.store.putSync(KEY_LAN_AMANE, this.lanAmane);
      this.store.putSync(KEY_LAN_USER, this.lanUser);
      this.store.putSync(KEY_WAN, this.wanAmane);
      this.store.putSync(KEY_WAN_USER, this.wanUser);
      this.store.putSync(KEY_SERVER_ID, this.serverId);
      this.store.putSync(KEY_MODE, this.mode);
      this.store.putSync(KEY_GACHA_COUNT, this.gachaCount);
      this.store.putSync(KEY_GACHA_AUTO, this.gachaAuto);
      this.store.flush().catch((error: BusinessError) => {
        console.error(`[avera] flush: ${error.code} ${error.message}`);
      });
      // Token 只存 HUKS 密文，绝不落明文
      SecureVault.saveToken(this.store, this.token, KEY_TOKEN_LEGACY).catch((error: BusinessError) => {
        console.error(`[avera] vault save: ${error.code}`);
      });
      this.sessionEpoch++;
      this.signedPlayUrls.clear();
      ExperienceFocus.syncSession();
      Downloader.syncScope();
    } catch (error) {
      const err = error as BusinessError;
      console.error(`[avera] save prefs: ${err.code}`);
    }
  }

  prefString(key: string, def: string): string {
    if (this.store === undefined) {
      return def;
    }
    try {
      const v: string = this.store.getSync(key, def) as string;
      return v === undefined || v === null ? def : v;
    } catch (error) {
      const err = error as BusinessError;
      console.error(`[avera] read pref ${key}: ${err.code} ${err.message}`);
      return def;
    }
  }

  prefSetString(key: string, value: string): void {
    if (this.store === undefined) {
      return;
    }
    try {
      this.store.putSync(key, value);
      this.store.flush().catch((error: BusinessError) => {
        console.error(`[avera] flush pref: ${error.code} ${error.message}`);
      });
    } catch (error) {
      const err = error as BusinessError;
      console.error(`[avera] save pref ${key}: ${err.code} ${err.message}`);
    }
  }

  useLan(): void {
    const u: string = this.lanUser.length > 0 ? this.lanUser : this.lanAmane;
    const changed: boolean = this.user !== u || this.onWan;
    this.amane = this.lanAmane.length > 0 ? this.lanAmane : u;
    this.user = u;
    this.onWan = false;
    if (changed) {
      imgCacheRouteChanged();
      this.sessionEpoch++;
      this.signedPlayUrls.clear();
      ExperienceFocus.syncSession();
    }
  }

  async preferLanForPlay(): Promise<boolean> {
    const lan: string = this.lanUser.length > 0 ? this.lanUser : this.lanAmane;
    if (!this.onWan || lan.length === 0) {
      return false;
    }
    const ok: boolean = await probe(`${lan}/api/v1/health`, 1200)
      || await probe(`${lan}/api/user/ping`, 1200);
    if (ok) {
      this.useLan();
      this.signedPlayUrls.clear();
      return true;
    }
    return false;
  }

  useWan(): void {
    const u: string = this.wanUser.length > 0 ? this.wanUser : this.wanAmane;
    const changed: boolean = this.user !== u || !this.onWan;
    this.amane = this.wanAmane;
    this.user = u;
    this.onWan = true;
    if (changed) {
      imgCacheRouteChanged();
      this.sessionEpoch++;
      this.signedPlayUrls.clear();
      ExperienceFocus.syncSession();
    }
  }

  isAdmin(): boolean {
    if (this.me === undefined) {
      return true; // 兼容无 /api/v1/auth/me 的旧服务
    }
    return this.me.role === 'admin';
  }

  canDownload(): boolean {
    return this.me === undefined ? true : (this.isAdmin() || this.me.can_download);
  }

  canUseAi(): boolean {
    return this.me === undefined ? true : (this.isAdmin() || this.me.can_use_ai);
  }

  canCast(): boolean {
    return this.me === undefined ? true : (this.isAdmin() || this.me.can_cast);
  }

  canEditMeta(): boolean {
    return this.me === undefined ? true : (this.isAdmin() || this.me.can_edit_meta);
  }

  applyMe(me: StoreUserMe | undefined): void {
    const prev: StoreUserMe | undefined = this.me;
    const prevLs: string = prev !== undefined && prev.local_scope !== undefined ? prev.local_scope.trim() : '';
    const nextLs: string = me !== undefined && me.local_scope !== undefined ? me.local_scope.trim() : '';
    this.me = me;
    this.meServerKey = me !== undefined ? this.serverScopeKey() : '';
    const nextScope: string = this.offlineScope();
    const userChanged: boolean = (prev !== undefined && (
      me === undefined || prev.user_id !== me.user_id || prev.username !== me.username || prevLs !== nextLs
    )) || (this.lastOfflineScope.length > 0 && nextScope !== this.lastOfflineScope);
    if (userChanged) {
      this.accountEpoch++;
      this.sessionEpoch++;
      this.detailCache.clear();
      this.signedPlayUrls.clear();
      this.rotatePageSession();
      this.favIds.clear();
      Tonight.reset();
      ExperienceFocus.resetSession();
    }
    this.persistOfflineScope(nextScope, me === undefined && (prev !== undefined || this.lastOfflineScope.length > 0));
    Downloader.syncScope();
    const isAdm: boolean = this.isAdmin();
    AppStorage.setOrCreate('averaUserRole', me !== undefined ? me.role : 'admin');
    AppStorage.setOrCreate('averaUserName', me !== undefined ? me.username : '');
    AppStorage.setOrCreate('averaDisplayName', me !== undefined ? (me.display_name || me.username) : '');
    AppStorage.setOrCreate('averaAvatarUrl', me !== undefined ? me.avatar_url : '');
    AppStorage.setOrCreate('averaIsAdmin', isAdm);
    AppStorage.setOrCreate('averaCanDownload', this.canDownload());
    AppStorage.setOrCreate('averaCanUseAi', this.canUseAi());
    AppStorage.setOrCreate('averaCanCast', this.canCast());
    AppStorage.setOrCreate('averaCanEditMeta', this.canEditMeta());
  }

  private rotatePageSession(): void {
    const scope: string = util.generateRandomUUID();
    imgCacheRouteChanged();
    bindPageSession(scope, true);
    this.prefSetString(KEY_PAGE_SESSION, scope);
    AppStorage.setOrCreate<string>('amaneSearchRecJson', '');
  }

  /** 登录成功、明确退出或更换服务时丢弃上一个账号的页面快照。 */
  replaceAccountSession(nextToken: string): void {
    this.rotatePageSession();
    this.accountEpoch++;
    this.sessionEpoch++;
    this.token = nextToken;
    this.imageToken = '';
    this.ready = false;
    this.me = undefined;
    this.meServerKey = '';
    this.persistOfflineScope('', true);
    this.libraries = [];
    this.favIds.clear();
    this.detailCache.clear();
    this.signedPlayUrls.clear();
    Tonight.reset();
    ExperienceFocus.resetSession();
    this.applyMe(undefined);
  }

  async clearAuthForSwitch(): Promise<void> {
    this.replaceAccountSession('');
    await this.saveAsync();
  }

  /** 捕获当前账号与服务器会话快照（不含明文凭据），用于阻断换号后的旧任务回写。 */
  captureSession(): AccountSession {
    const lan: string = this.lanUser.length > 0 ? this.lanUser : this.lanAmane;
    const wan: string = this.wanUser.length > 0 ? this.wanUser : this.wanAmane;
    return {
      accountEpoch: this.accountEpoch,
      serverId: this.serverId,
      userId: this.me !== undefined ? this.me.user_id : 0,
      username: this.me !== undefined ? this.me.username : '',
      tokenHash: tokenFingerprint(this.token),
      lanBase: lan,
      wanBase: wan
    };
  }

  /** 判断先前捕获的会话是否仍然归属当前账号与同一服务器（允许同服 LAN/WAN 切换）。 */
  isSessionCurrent(bound: AccountSession): boolean {
    if (bound.accountEpoch !== this.accountEpoch) {
      return false;
    }
    const curHash: string = tokenFingerprint(this.token);
    if (bound.tokenHash.length > 0 && curHash !== bound.tokenHash) {
      return false;
    }
    if (bound.tokenHash.length === 0 && curHash.length > 0) {
      return false;
    }
    if (bound.serverId.length > 0 && this.serverId.length > 0 && bound.serverId !== this.serverId) {
      return false;
    }
    if (bound.userId > 0 && this.me !== undefined && this.me.user_id !== bound.userId) {
      return false;
    }
    if (bound.username.length > 0 && this.me !== undefined && this.me.username !== bound.username) {
      return false;
    }
    if (bound.serverId.length === 0 && this.serverId.length === 0) {
      if (this.user.length > 0 && this.user !== bound.lanBase && this.user !== bound.wanBase) {
        return false;
      }
    }
    return true;
  }

  private serverScopeKey(): string {
    const s: AccountSession = this.captureSession();
    if (s.serverId.trim().length > 0) {
      return `sid:${s.serverId.trim()}`;
    }
    const cur: string = trimBase(this.user);
    if (cur.length > 0 && cur !== s.lanBase && cur !== s.wanBase) {
      return `url:${cur}`;
    }
    return (s.lanBase.length > 0 || s.wanBase.length > 0) ? `url:${s.lanBase}|${s.wanBase}` : '';
  }

  /** 当前账号与服务器的离线隔离作用域（非凭据稳定键；未确认归属返回空串）。 */
  offlineScope(): string {
    const srv: string = this.serverScopeKey();
    if (this.me !== undefined) {
      if (this.meServerKey.length > 0 && srv.length > 0 && srv !== this.meServerKey
        && !(this.meServerKey.startsWith('url:') && srv.startsWith('sid:'))) {
        return '';
      }
      const ls: string = this.me.local_scope !== undefined ? this.me.local_scope.trim() : '';
      if (ls.length > 0) {
        return encodeScopeSegment('ls', ls);
      }
      const uname: string = this.me.username.trim();
      const libs: string = this.me.allowed_library_ids === null
        ? 'all' : JSON.stringify(this.me.allowed_library_ids.slice().sort());
      return (srv.length > 0 && (this.me.user_id > 0 || uname.length > 0))
        ? encodeScopeSegment('fb', `${srv}|u:${this.me.user_id}:${uname}|lib:${libs}`) : '';
    }
    const tokHash: string = tokenFingerprint(this.token);
    const saved: string = (srv.length > 0 && tokHash.length > 0) ? this.prefString(KEY_OFFLINE_SCOPE, '') : '';
    if (saved.length > 0) {
      const p: string[] = saved.split('\n');
      if (p.length === 3 && p[0] === srv && p[1] === tokHash && p[2].length > 0) {
        return p[2];
      }
    }
    return '';
  }

  private persistOfflineScope(scope: string, clear: boolean = false): void {
    const srv: string = this.serverScopeKey();
    if (scope.length > 0 && srv.length > 0) {
      this.prefSetString(KEY_OFFLINE_SCOPE, `${srv}\n${tokenFingerprint(this.token)}\n${scope}`);
    } else if (clear) {
      this.prefSetString(KEY_OFFLINE_SCOPE, '');
    }
    this.lastOfflineScope = scope;
  }

  private streamCacheScope(): string {
    const uid: number = this.me !== undefined ? this.me.user_id : 0;
    const uname: string = this.me !== undefined ? this.me.username : '';
    return `${this.sessionEpoch}|${this.accountEpoch}|${this.user}|${this.serverId}|${this.playbackSource}|${uid}|${uname}|${tokenFingerprint(this.token)}`;
  }

  async resolve(): Promise<string> {
    await this.ensureVaultReady();
    if (this.mode === MODE_LAN) {
      this.useLan();
      return this.user;
    }
    if (this.mode === MODE_WAN) {
      this.useWan();
      return this.user;
    }
    const lanTarget: string = this.lanUser.length > 0 ? this.lanUser : this.lanAmane;
    let lanOk: boolean = lanTarget.length > 0 && (
      await probe(`${lanTarget}/api/v1/health`, 2500)
      || await probe(`${lanTarget}/api/user/ping`, 2000)
    );
    // 换 IP 无感自愈：按永久 server_id 在局域网内重找，仅更新 LAN 地址，绝不覆盖外网地址
    if (!lanOk && this.serverId.length > 0) {
      try {
        const healed: DiscoveredServer | undefined = await healLanUrlByServerId(this.serverId, lanTarget);
        if (healed !== undefined && healed.url.length > 0) {
          this.lanAmane = trimBase(healed.url);
          this.lanUser = trimBase(healed.url);
          this.save();
          lanOk = true;
          console.info('[avera] LAN IP self-healed');
        }
      } catch (_ignored) {
        // ignore healing failure and fall back to WAN
      }
    }
    if (lanOk || this.wanAmane.length === 0) {
      this.useLan();
    } else {
      this.useWan();
    }
    return this.user;
  }

  async loadConfig(withFavorites: boolean = false): Promise<void> {
    await this.ensureVaultReady();
    // These two optional reads are independent. Wait for both before
    // publishing either and preserve the original application order.
    const epoch: number = this.sessionEpoch;
    const page: string = pageSession();
    const account: AccountSession = this.captureSession();
    const requests: Promise<string>[] = [
      httpGet(`${this.user}/api/v1/capabilities`, this.token).catch((): string => 'null')
    ];
    if (this.token.length > 0) {
      requests.push(httpGet(`${this.user}/api/v1/auth/me`, this.token).catch((): string => 'null'));
    }
    const replies: string[] = await Promise.all(requests);
    if (epoch !== this.sessionEpoch || page !== pageSession() || account.serverId !== this.serverId ||
      !this.isSessionCurrent(account)) {
      throw new HttpError(-2, '账号或服务器已切换，请重新打开查看');
    }
    // 1. 应用服务端能力清单（预告片开关 / 管家 / 订阅池 / 插件发现）
    try {
      const capObj = JSON.parse(replies[0]) as Record<string, Object>;
      if (capObj !== undefined && capObj !== null) {
        AppConfig.applyCapabilities(capObj);
      }
    } catch (_ignored) {
      // 兼容旧服务端无 /api/v1/capabilities
    }
    // 2. 应用当前登录用户与 RBAC 能力边界，再读取当前会话的配置。
    let verified: boolean = false;
    if (replies.length > 1) {
      try {
        const r = JSON.parse(replies[1]) as Record<string, Object>;
        if (r !== undefined && r !== null && typeof r['username'] === 'string') {
          const allowedRaw = r['allowed_library_ids'];
          const allowed: string[] | null = Array.isArray(allowedRaw) ? (allowedRaw as string[]) : null;
          const budgetRaw = r['ai_daily_budget_usd'];
          const budget: number | null = typeof budgetRaw === 'number' && isFinite(budgetRaw) ? budgetRaw : null;
          this.applyMe({
            user_id: typeof r['user_id'] === 'number' ? (r['user_id'] as number) : Number(r['id'] ?? 0),
            username: r['username'] as string,
            display_name: (typeof r['display_name'] === 'string' && (r['display_name'] as string).length > 0)
              ? (r['display_name'] as string) : (r['username'] as string),
            avatar_url: typeof r['avatar_url'] === 'string' ? (r['avatar_url'] as string) : '',
            role: typeof r['role'] === 'string' ? (r['role'] as string) : 'viewer',
            can_download: r['can_download'] === undefined ? true : Boolean(r['can_download']),
            can_use_ai: r['can_use_ai'] === undefined ? true : Boolean(r['can_use_ai']),
            ai_daily_budget_usd: budget,
            can_cast: r['can_cast'] === undefined ? true : Boolean(r['can_cast']),
            can_edit_meta: Boolean(r['can_edit_meta']),
            max_concurrent_sessions: typeof r['max_concurrent_sessions'] === 'number' ? (r['max_concurrent_sessions'] as number) : 0,
            allowed_library_ids: allowed,
            local_scope: typeof r['local_scope'] === 'string' ? (r['local_scope'] as string).trim() : ''
          });
          verified = this.me !== undefined && this.me.user_id > 0 && this.me.username.length > 0;
        }
      } catch (_ignored) {
        // 兼容旧服务端无 /api/v1/auth/me
      }
    }
    // 3. 拉取兼容配置（playback_source / libraries）
    // Only overlap the authenticated cold reads. Reconnects, legacy and guest
    // sessions keep their existing sequential path. Publish config first.
    const bound: AccountSession = this.captureSession();
    const route: number = this.sessionEpoch;
    const scope: string = pageSession();
    const config: Promise<string> = httpGet(`${this.user}/api/user/config`, this.token);
    let favorites: Promise<StartupFavorites> | undefined = undefined;
    if (withFavorites && !this.ready && verified && this.token.length > 0) {
      favorites = httpGet(`${this.user}/api/user/favorites/ids`, this.token)
        .then((body: string): StartupFavorites => { return { text: body }; })
        .catch((err: HttpError): StartupFavorites => { return { text: '', failure: err }; });
    }
    const text: string = await config;
    if (route !== this.sessionEpoch || scope !== pageSession() || !this.isSessionCurrent(bound)) {
      throw new HttpError(-2, '账号或服务器已切换，请重新打开查看');
    }
    const cfg: ClientConfig = JSON.parse(text) as ClientConfig;
    this.imageToken = cfg.image_token === undefined || cfg.image_token === null ? '' : cfg.image_token;
    this.playbackSource = cfg.playback_source !== undefined && cfg.playback_source.length > 0
      ? cfg.playback_source : 'avera.local';
    this.libraries = Array.isArray(cfg.libraries) ? cfg.libraries : [];
    this.ready = true;
    this.persistOfflineScope(this.offlineScope());
    Downloader.syncScope();
    ExperienceFocus.onSessionReady();
    if (!withFavorites) { return; }
    if (favorites === undefined) {
      await this.loadFavIds();
      return;
    }
    const reply: StartupFavorites = await favorites;
    if (route !== this.sessionEpoch || scope !== pageSession() || !this.isSessionCurrent(bound)) {
      throw new HttpError(-2, '账号或服务器已切换，请重新打开查看');
    }
    if (reply.failure !== undefined) { throw reply.failure; }
    this.applyFavIds(reply.text);
  }

  async loadFavIds(): Promise<void> {
    const text: string = await httpGet(`${this.user}/api/user/favorites/ids`, this.token);
    this.applyFavIds(text);
  }

  private applyFavIds(text: string): void {
    const obj: Record<string, number[]> = JSON.parse(text) as Record<string, number[]>;
    const ids: Set<number> = new Set<number>();
    const list: number[] = obj.ids;
    if (Array.isArray(list)) {
      for (let i = 0; i < list.length; i++) {
        ids.add(list[i]);
      }
    }
    this.favIds = ids;
  }

  cacheDetail(detail: ItemDetail): void {
    if (detail.id > 0) {
      this.detailCache.set(detail.id, detail);
    }
  }

  takeDetail(id: number): ItemDetail | undefined {
    const hit: ItemDetail | undefined = this.detailCache.get(id);
    if (hit !== undefined) {
      this.detailCache.delete(id);
    }
    return hit;
  }

  isFav(id: number): boolean {
    return this.favIds.has(id);
  }

  async toggleFav(id: number): Promise<boolean> {
    const on: boolean = this.favIds.has(id);
    if (on) {
      await httpDelete(`${this.user}/api/user/favorites/${id}`, this.token);
      this.favIds.delete(id);
      return false;
    }
    await httpPut(`${this.user}/api/user/favorites/${id}`, this.token, '{}');
    this.favIds.add(id);
    return true;
  }

  private purgeSignedUrlsFor(metadataId: number): void {
    const prefix: string = `${metadataId}:`;
    const staleKeys: string[] = [];
    this.signedPlayUrls.forEach((_entry: SignedUrlEntry, k: string) => {
      if (k.startsWith(prefix)) {
        staleKeys.push(k);
      }
    });
    for (let i = 0; i < staleKeys.length; i++) {
      this.signedPlayUrls.delete(staleKeys[i]);
    }
  }

  private getValidSignedUrl(cacheKey: string, expectedScope: string): string {
    const hit: SignedUrlEntry | undefined = this.signedPlayUrls.get(cacheKey);
    if (hit === undefined) {
      return '';
    }
    if (hit.scope !== expectedScope || Date.now() - hit.at >= SIGNED_URL_TTL_MS) {
      this.signedPlayUrls.delete(cacheKey);
      return '';
    }
    return hit.url;
  }

  private fallbackPlayUrl(metadataId: number, fileKey: string): string {
    const base: string = `${this.user}/api/user/play/${this.playbackSource}/${metadataId}`;
    return fileKey.length > 0 ? `${base}?key=${encodeURIComponent(fileKey)}` : base;
  }

  /** 判断指定版本是否已有本地离线缓存。 */
  hasOfflineCache(metadataId: number, fileKey: string): boolean {
    const key: string = fileKey.trim();
    if (metadataId <= 0 || key.length === 0) {
      return false;
    }
    return Downloader.localPathOf(metadataId, key).length > 0;
  }

  /** 将服务端返回的短期 HMAC 签名流地址写入内存缓存（绑定当前服务器与账号作用域）。 */
  cacheSignedStreams(metadataId: number, streams: StreamItem[], scope: string = '', baseUser: string = ''): void {
    const useScope: string = scope.length > 0 ? scope : this.streamCacheScope();
    if (useScope !== this.streamCacheScope()) {
      return;
    }
    const useBase: string = baseUser.length > 0 ? baseUser : this.user;
    const now: number = Date.now();
    // 先清掉该条目的旧缓存，避免已失效/已下线版本在刷新后残留复活
    this.purgeSignedUrlsFor(metadataId);
    for (let i = 0; i < streams.length; i++) {
      const s: StreamItem = streams[i];
      if (s.url !== undefined && s.url.length > 0) {
        const full: string = s.url.startsWith('http://') || s.url.startsWith('https://')
          ? s.url : `${useBase}${s.url}`;
        const key: string = s.key.trim();
        if (key.length > 0) {
          this.signedPlayUrls.set(`${metadataId}:${key}`, { url: full, at: now, scope: useScope });
        }
        if (i === 0) {
          this.signedPlayUrls.set(`${metadataId}:`, { url: full, at: now, scope: useScope });
        }
      }
    }
  }

  /**
   * 同步读取缓存中的短期 HMAC 签名流地址（绝不拼 `?token=`）。
   * 未命中缓存时调用方应优先使用 `await ensurePlaySource(id, key)` 获取最新签名。
   */
  playUrl(metadataId: number, fileKey: string = ''): string {
    const key: string = fileKey.trim();
    const curScope: string = this.streamCacheScope();
    const hit: string = this.getValidSignedUrl(`${metadataId}:${key}`, curScope);
    if (hit.length > 0) {
      return hit;
    }
    if (key.length === 0) {
      const defHit: string = this.getValidSignedUrl(`${metadataId}:`, curScope);
      if (defHit.length > 0) {
        return defHit;
      }
    }
    return this.fallbackPlayUrl(metadataId, key);
  }

  /**
   * 异步获取短期 HMAC 签名播放地址（`/api/v1/media/play/{sid}?mode=direct&exp=&sig=`），零 `?token=`。
   * - 显式指定 fileKey 时只认该 key，找不到绝不回退到首条，而是按精确 key 降级；
   * - 过期缓存立即淘汰，绝不复活；
   * - 异步期间切换服务器/账号/链路时，丢弃返回且绝不入缓存。
   */
  async resolveSignedPlayUrl(metadataId: number, fileKey: string = ''): Promise<string> {
    const key: string = fileKey.trim();
    const reqScope: string = this.streamCacheScope();
    const reqUser: string = this.user;
    const reqSource: string = this.playbackSource;
    const reqToken: string = this.token;
    const cacheKey: string = `${metadataId}:${key}`;
    const hit: string = this.getValidSignedUrl(cacheKey, reqScope);
    if (hit.length > 0) {
      return hit;
    }
    try {
      const text: string = await httpGet(
        `${reqUser}/api/user/streams/${encodeURIComponent(reqSource)}/${metadataId}`,
        reqToken
      );
      if (this.streamCacheScope() !== reqScope) {
        return '';
      }
      const parsed = JSON.parse(text) as StreamList;
      const items: StreamItem[] = safeStreams(parsed);
      this.cacheSignedStreams(metadataId, items, reqScope, reqUser);
      if (key.length > 0) {
        const exact: string = this.getValidSignedUrl(cacheKey, reqScope);
        if (exact.length > 0) {
          return exact;
        }
        return this.fallbackPlayUrl(metadataId, key);
      }
      const first: string = this.getValidSignedUrl(`${metadataId}:`, reqScope);
      if (first.length > 0) {
        return first;
      }
    } catch (error) {
      const e = error as BusinessError;
      console.info(`[avera] resolveSignedPlayUrl(${metadataId}) code=${e.code}`);
    }
    if (this.streamCacheScope() !== reqScope) {
      return '';
    }
    return this.playUrl(metadataId, key);
  }

  /** 同步播放源：优先本地离线缓存，其次已缓存的 HMAC 签名流。 */
  playSource(metadataId: number, fileKey: string = ''): string {
    const key: string = fileKey.trim();
    if (key.length > 0) {
      const local: string = Downloader.localPathOf(metadataId, key);
      if (local.length > 0) {
        Downloader.markOpened(metadataId, key);
        return `file://${local}`;
      }
    }
    return this.playUrl(metadataId, key);
  }

  /** 异步播放源：优先本地离线缓存，否则确保拿到有效 12h HMAC 签名直链再交由 mpv 起播。 */
  async ensurePlaySource(metadataId: number, fileKey: string = ''): Promise<string> {
    const key: string = fileKey.trim();
    if (key.length > 0) {
      const local: string = Downloader.localPathOf(metadataId, key);
      if (local.length > 0) {
        Downloader.markOpened(metadataId, key);
        return `file://${local}`;
      }
    }
    return this.resolveSignedPlayUrl(metadataId, key);
  }

  localSubtitle(id: string): string {
    const scope: string = id.length > 0 ? this.offlineScope() : '';
    const raw: string = scope.length > 0 ? this.prefString(`offline_subs:${scope}`, '') : '';
    if (raw.length === 0) {
      return '';
    }
    try {
      const map = JSON.parse(raw) as Record<string, string>;
      const p = map[id];
      return (p !== undefined && p !== null && Downloader.isScopedPath(p, scope)) ? `file://${p}` : '';
    } catch (err) {
      return '';
    }
  }

  /**
   * 图片 URL 归一：AVera 服务端全量经 `public_image_url()` 下发分桶 HMAC 签名 URL（`?exp=&sig=`），
   * 客户端直接拼接站点前缀，**严禁再追加 `?token=`**。
   */
  imgPlain(raw: string): string {
    if (raw.length === 0) {
      return '';
    }
    if (raw.startsWith('http://') || raw.startsWith('https://') || raw.startsWith('file://')) {
      return raw;
    }
    if (raw.startsWith('/')) {
      return `${this.user}${raw}`;
    }
    return raw;
  }

  img(raw: string): string {
    return imgCacheUrl(this.imgPlain(raw));
  }
}
