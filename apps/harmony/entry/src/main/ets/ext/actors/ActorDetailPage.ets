import { router } from '@kit.ArkUI';
import { setPageFullScreen } from '../../common/PageFullscreen';
import { BusinessError } from '@kit.BasicServicesKit';
import { fileIo } from '@kit.CoreFileKit';
import { photoAccessHelper } from '@kit.MediaLibraryKit';
import { util } from '@kit.ArkTS';
import { cachedBody, HttpError, httpGet, httpPost } from '../../common/Http';
import { cachePut } from '../../common/PageCache';
import { AccountSession, Store } from '../../common/Store';
import { portraitChanged } from './ActorTypes';
import { Theme } from '../../common/Theme';
import { rateColor, rateLabel, StarPick } from '../../common/RateStyle';
import { DetailParams, ItemDetail } from '../../common/Types';
import { posterItem } from '../../common/Util';
import { PosterCard } from '../../view/PosterCard';
import { StillsWall } from '../../view/StillsWall';
import { ContrastFlipCard, ContrastPair } from '../../view/ContrastFlipCard';
import { Haptics } from '../../common/Haptics';
import { GlassBack, GlassGlyph } from '../../view/GlassKit';
import { ActorLocalCopySheet } from '../../view/ActorLocalCopySheet';
import { safeDetail } from '../../common/Safe';
import { AppConfig } from '../../common/AppConfig';
import { ActorIngestButton } from '../ingest/IngestTriage';
import {
  ActorDetail, ActorMediaItem, ActorMediaList, ActorParams, ActorStill, ActorStillList,
  emptyActorDetail, safeActorDetail, safeActorMediaList, safeActorStills
} from './ActorTypes';

const WORK_PAGE: number = 18;
/** 一屏摆几张剧照（两列 × 5 行）。 */
const STILL_COUNT: number = 10;
/** 一次抓一批存本地：换一批先轮换这批，不用等网络（服务端上限 36）。 */
const STILL_POOL: number = 30;
const PREF_REDUCE_MOTION: string = 'reduce_motion';
const LIVE_PORTRAIT_POLL_MS: number = 3000;

type LivePortraitTaskState =
  'idle' | 'pending' | 'running' | 'paused' | 'stopped' | 'changed' | 'miss' | 'error' | 'full' | 'ready';

type LivePortraitTaskAction = 'pause' | 'resume' | 'stop';

type LiveTaskTrigger = 'initial' | 'poll' | 'resume_show' | 'manual' | 'start' | 'control';

interface LivePortraitStartBody {
  background: boolean;
  regenerate: boolean;
}

interface LivePortraitTaskActionBody {
  action: LivePortraitTaskAction;
}

interface LivePortraitResp {
  ok?: boolean;
  state?: string;
  message?: string;
  actor_id?: number;
  updated?: number;
  auto?: boolean;
  checked?: number;
  frames?: number;
  live_portrait?: string;
  avatar?: string;
  error?: string;
  detail?: string;
  reason?: string;
}

interface FetchResult {
  ok: boolean;
  added: number;
  total: number;
  note: string;
  items: string[];
  source: string;
}

interface WardrobeStill {
  still_key: string;
  url: string;
  portrait_url?: string;
  metadata_id: number;
  number: string;
  title: string;
  score: number;
}

interface WardrobeOutfit {
  id?: string;
  term?: string;
  name: string;
  count: number;
  film_count: number;
  cover: string;
  stills: WardrobeStill[];
}

interface WardrobePeer {
  actor_id: number;
  name: string;
  avatar?: string;
  cover?: string;
  count?: number;
  film_count?: number;
}

interface WardrobePeersResp {
  ok?: boolean;
  items?: WardrobePeer[];
  peers?: WardrobePeer[];
}

interface WardrobeResp {
  ok: boolean;
  outfits: WardrobeOutfit[];
  outfit?: WardrobeOutfit[];
  look?: WardrobeOutfit[];
  state?: WardrobeOutfit[];
}

interface ActorSnsLink {
  platform: string;
  url: string;
  handle: string;
  verified: number;
}

interface ActorSnsResp {
  ok: boolean;
  links: ActorSnsLink[];
}

interface ContrastBoxResp {
  ok: boolean;
  has_external: boolean;
  pairs: ContrastPair[];
}

interface WebNavParams {
  url: string;
  title: string;
}

/** 全屏看写真（pages/ImageViewerPage）的入参。 */
interface ViewerParams {
  urls: string[];
  index: number;
  title: string;
}

/**
 * 公开扩展 actors：演员详情沉浸页。
 *
 * 用 List 而不是 Scroll 包 Grid：List 有 onReachEnd 可以自动续页，
 * 也避免 ArkUI 里嵌套滚动容器抢手势的问题。作品按「每 3 个一组」拆成
 * Row 渲染，宽度自适应不同屏幕，不需要给 Grid 硬算高度。
 */
interface ActorSeriesItem {
  id: number;
  name: string;
  count: number;
  poster: string;
}

/** 跳系列页用的参数（结构同 FacetParams，这里只用到三项）。 */
interface SeriesNav {
  kind: string;
  id: number;
  name: string;
}

@Entry
@Component
struct ActorDetailPage {
  @State data: ActorDetail = emptyActorDetail();
  @State works: ActorMediaItem[] = [];
  @State rows: ActorMediaItem[][] = [];
  @State total: number = 0;
  @State loading: boolean = true;
  @State loadingMore: boolean = false;
  @State expanded: boolean = false;
  @State stills: ActorStill[] = [];
  // 剧照瀑布流只吃 url 数组；点第 i 张要回到 stills[i]，所以两份同步维护
  @State stillUrls: string[] = [];
  // 比例必须走 @State：以前是普通字段，传给 StillsWall 的永远是空数组，
  // 于是首帧全按 3:2 铺、图片加载完再重排 —— 用户看到的就是「先方块后瀑布流」。
  @State stillRatios: number[] = [];
  @State stillLiveUrls: string[] = [];
  /** 一次抓一批（STILL_POOL 张）存在本地，换一批先在这批里轮换 → 瞬时，不等网络。 */
  private pool: ActorStill[] = [];
  private poolRatios: number[] = [];
  private poolCursor: number = 0;
  @State zoomOn: boolean = false;
  @State zoomUrl: string = '';
  @State zoomScale: number = 0.94;
  @State zoomBlur: number = 18;
  @State zoomFade: number = 1;
  @State showPhotoWall: boolean = false;
  @State showAddPhoto: boolean = false;
  @State photoUrl: string = '';
  @State addingPhoto: boolean = false;
  @State fetchingPhoto: boolean = false;
  @State stillsLoading: boolean = false;
  /** 参演系列（服务端聚合，按参演片数倒序）。 */
  @State series: ActorSeriesItem[] = [];
  @State error: string = '';
  @State toast: string = '';
  /** 是否已收藏这位演员（旁挂 user.db；上游 actors 没有收藏列）。 */
  @State fav: boolean = false;
  @State favBusy: boolean = false;
  /** Phase 3a：发售雷达追更状态。 */
  @State radarFollow: boolean = false;
  @State radarOwned: number = 0;
  @State radarTotal: number = 0;
  @State radarBusy: boolean = false;
  @State showActorLocalCopy: boolean = false;
  /** Phase 4：演员「人设衣橱」三维度（穿搭/外观/状态）与同款联想弹层。 */
  @State outfits: WardrobeOutfit[] = [];
  @State wardrobeOutfit: WardrobeOutfit[] = [];
  @State wardrobeLook: WardrobeOutfit[] = [];
  @State wardrobeState: WardrobeOutfit[] = [];
  @State wardrobeDim: string = 'outfit';
  @State wardrobePeers: WardrobePeer[] = [];
  @State wardrobePeersLoading: boolean = false;
  @State activeOutfit: WardrobeOutfit | undefined = undefined;
  @State outfitViewMode: string = 'stills';
  /** Phase 5c：官方 SNS 快捷跳转 & 反差翻卡盲盒。 */
  @State snsLinks: ActorSnsLink[] = [];
  @State contrastPairs: ContrastPair[] = [];
  @State contrastLiveMap: Record<string, string> = {};
  @State contrastFlipped: boolean = false;
  @State contrastLoading: boolean = true;
  @State contrastFallback: boolean = false;
  @StorageProp('amaneFx') fx: number = 2;
  @StorageProp('amaneReduceMotion') reduceMotion: boolean = false;
  @State private prefReduceMotion: boolean = false;
  @State private pageActive: boolean = true;
  @State private livePortraitEnabled: boolean = false;
  @State private liveTaskBusy: boolean = false;
  @State private liveTaskChecking: boolean = false;
  @State private liveTaskState: LivePortraitTaskState = 'idle';
  @State private liveTaskMessage: string = '';
  @State private liveTaskNotice: string = '';
  @State private liveTaskCompletedInSession: boolean = false;
  @State private liveTaskStartFailed: boolean = false;
  @State private liveTaskChecked: number = 0;
  @State private liveTaskFrames: number = 0;
  @State private livePortraitBrokenUrl: string = '';
  @State private livePortraitReadyUrl: string = '';
  @State private avatarBrokenUrl: string = '';
  @State private heroVisible: boolean = true;
  private contrastRequest: number = 0;
  private stillRequest: number = 0;
  private detailRequest: number = 0;
  private livePortraitRequest: number = 0;
  private liveTaskRequest: number = 0;
  private liveRefreshRequest: number = 0;
  private livePollTimer: number = -1;
  private liveTaskInFlight: boolean = false;
  private liveTaskUserRequested: boolean = false;
  private liveTaskRegenerate: boolean = false;
  private liveTaskInitKey: string = '';
  private liveTaskSyncedKey: string = '';
  private liveTaskSession: AccountSession | undefined = undefined;
  private livePageWasHidden: boolean = false;
  private destroyed: boolean = false;
  private toastTimer: number = -1;
  private wallTimer: number = -1;
  private wallBeat: number = 0;
  private wallVisible: boolean = false;
  private extrasFor: string = '';
  private actorId: number = 0;
  private pendingName: string = '';

  aboutToAppear(): void {
    this.destroyed = false;
    this.pageActive = true;
    this.livePortraitEnabled = false;
    this.liveTaskBusy = false;
    this.liveTaskChecking = false;
    this.liveTaskState = 'idle';
    this.liveTaskMessage = '';
    this.liveTaskNotice = '';
    this.liveTaskCompletedInSession = false;
    this.liveTaskStartFailed = false;
    this.livePortraitBrokenUrl = '';
    this.livePortraitReadyUrl = '';
    this.avatarBrokenUrl = '';
    this.heroVisible = true;
    this.detailRequest++;
    this.livePortraitRequest++;
    this.liveTaskRequest++;
    this.liveRefreshRequest++;
    this.stopLivePoll();
    this.liveTaskInFlight = false;
    this.liveTaskChecked = 0;
    this.liveTaskFrames = 0;
    this.liveTaskUserRequested = false;
    this.liveTaskRegenerate = false;
    this.liveTaskInitKey = '';
    this.liveTaskSyncedKey = '';
    this.liveTaskSession = undefined;
    this.livePageWasHidden = false;
    this.prefReduceMotion = Store.I.prefString(PREF_REDUCE_MOTION, '0') === '1';
    const p = router.getParams() as ActorParams;
    if (p !== undefined && p !== null) {
      this.actorId = Number(p.id);
      this.pendingName = p.name === undefined || p.name === null ? '' : p.name;
    }
    this.load();
    this.loadSeries();
    // 作品、雷达和社媒仍立即加载。写真和衣橱等详情确认性别后再取。
    if (this.actorId > 0) {
      this.loadWorks(0, false);
      this.loadRadarState();
      this.loadSns();
    }
  }

  private worksRequest: number = 0;
  aboutToDisappear(): void {
    this.destroyed = true;
    this.contrastRequest++;
    this.stillRequest++;
    this.worksRequest++;
    this.detailRequest++;
    this.livePortraitRequest++;
    this.liveTaskRequest++;
    this.liveRefreshRequest++;
    this.pageActive = false;
    this.stopWallMotion();
    this.stopLivePoll();
    this.liveTaskInFlight = false;
    this.liveTaskBusy = false;
    this.liveTaskChecking = false;
    this.livePortraitReadyUrl = '';
    if (this.toastTimer >= 0) {
      clearTimeout(this.toastTimer);
      this.toastTimer = -1;
    }
  }

  // A warm first frame can contain personal ratings and signed local images.
  private detailCacheKey(id: number, session: AccountSession): string {
    return `actor-detail:${session.serverId}:${session.lanBase}:${session.wanBase}:${session.userId}:${session.tokenHash}:${id}`;
  }

  private async load(): Promise<void> {
    if (this.actorId <= 0) {
      this.error = '没有找到该演员的资料';
      this.loading = false;
      return;
    }
    const targetActorId: number = this.actorId;
    const session: AccountSession = Store.I.captureSession();
    const requestId: number = ++this.detailRequest;
    const url: string = `${Store.I.user}/api/user/actors/${targetActorId}`;
    const key: string = this.detailCacheKey(targetActorId, session);
    const stale: string | undefined = cachedBody(key);
    if (stale !== undefined) {
      try {
        this.data = safeActorDetail(JSON.parse(stale) as ActorDetail);
        this.fav = this.data.isFavorite;
        this.myStars = this.data.myRating === undefined ? 0 : this.data.myRating;
        this.loading = false;
      } catch (_ce) {}
    }
    try {
      const previousPortrait: string = this.livePortraitUrl();
      const text: string = await httpGet(url, Store.I.token);
      if (this.destroyed || requestId !== this.detailRequest ||
        targetActorId !== this.actorId || !Store.I.isSessionCurrent(session)) {
        return;
      }
      const next: ActorDetail = safeActorDetail(JSON.parse(text) as ActorDetail);
      if (previousPortrait !== this.livePortraitUrl()) {
        // The user made a portrait while this detail was still loading.
        next.avatar = this.data.avatar;
        next.live_portrait = this.data.live_portrait;
      }
      if (next.avatar !== this.data.avatar) {
        this.avatarBrokenUrl = '';
      }
      if (next.live_portrait !== this.data.live_portrait) {
        this.livePortraitBrokenUrl = '';
        this.livePortraitReadyUrl = '';
      }
      this.data = next;
      this.loadWallExtras();
      this.fav = this.data.isFavorite;
      this.myStars = this.data.myRating === undefined ? 0 : this.data.myRating;
      cachePut(key, JSON.stringify(next), 1800000);
      this.liveTaskSession = session;
      if (this.canGenerateLivePortrait()) {
        const initKey: string = `${targetActorId}:${session.serverId}:${session.userId}:${session.tokenHash}`;
        if (this.liveTaskInitKey !== initKey) {
          this.liveTaskInitKey = initKey;
          this.queryLivePortraitTask('initial');
        }
      } else {
        this.resetLiveTaskState();
      }
    } catch (err) {
      if (this.destroyed || requestId !== this.detailRequest ||
        targetActorId !== this.actorId || !Store.I.isSessionCurrent(session)) {
        return;
      }
      const e = err as BusinessError;
      console.error(`[amane] actor detail: ${e.code} ${e.message}`);
      if (this.data.id <= 0) {
        this.error = '加载失败，点这里重试';
      } else {
        this.loadWallExtras();
      }
      this.loading = false;
      return;
    }
    this.loading = false;
  }

  /**
   * 随机剧照墙：每张图带影片 id，点图直接跳对应影片详情。
   *
   * 「再抽一次」不再每次都等网络：一次抓 STILL_POOL 张（服务端连真实比例一起给），
   * 之后每点一次就在本地池里往后挪一格窗口，瞬时出图；池子用完才去抓下一批。
   * 因为比例是现成的，瀑布流首帧就是最终版式，不会先方块再跳位。
   */
  private async loadStills(fromRefresh: boolean = false): Promise<void> {
    if (this.actorId <= 0 || this.stillsLoading) {
      return;
    }
    // 池子里还有余量：直接轮换，零网络
    if (fromRefresh && this.pool.length >= this.poolCursor + STILL_COUNT) {
      this.showSlice(this.poolCursor);
      this.poolCursor += STILL_COUNT;
      return;
    }
    this.stillsLoading = true;
    const session: AccountSession = Store.I.captureSession();
    const requestId: number = ++this.stillRequest;
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/actors/${this.actorId}/stills?limit=${STILL_POOL}`, Store.I.token);
      if (requestId !== this.stillRequest || !Store.I.isSessionCurrent(session)) {
        return;
      }
      const list: ActorStill[] = safeActorStills(JSON.parse(text) as ActorStillList);
      if (list.length > 0) {
        const ratios: number[] = [];
        for (let i = 0; i < list.length; i++) {
          ratios.push(list[i].ratio);
        }
        this.pool = list;
        this.poolRatios = ratios;
        this.poolCursor = 0;
        this.showSlice(0);
        this.poolCursor = STILL_COUNT;
      }
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] actor stills: ${e.code} ${e.message}`);
    } finally {
      if (requestId === this.stillRequest) {
        this.stillsLoading = false;
      }
    }
  }

  private isReducedMotion(): boolean {
    return this.fx <= 0 || this.reduceMotion || this.prefReduceMotion;
  }

  private showGallery(): boolean {
    const sex: string = this.data.gender.trim().toLowerCase();
    return this.data.id > 0 && sex !== 'male' && sex !== 'm' && sex !== '男';
  }

  private loadWallExtras(): void {
    const key: string = this.actorId.toString() + ':' + this.showGallery().toString();
    if (key === this.extrasFor) {
      return;
    }
    this.extrasFor = key;
    if (this.showGallery()) {
      this.loadWardrobe();
      this.loadContrastBox(false);
    } else {
      this.contrastRequest++;
      this.contrastPairs = [];
      this.contrastLiveMap = {};
      this.contrastFallback = true;
      this.contrastLoading = false;
      this.loadStills();
    }
  }

  private stopWallMotion(): void {
    if (this.wallTimer >= 0) {
      clearInterval(this.wallTimer);
      this.wallTimer = -1;
    }
  }

  private syncWallMotion(): void {
    this.stopWallMotion();
    if (!this.wallVisible || !this.pageActive || this.destroyed || this.isReducedMotion()) {
      return;
    }
    this.wallTimer = setInterval(() => {
      if (!this.canPlayStillsLive() || !this.wallVisible) {
        return;
      }
      this.wallBeat++;
      if (this.contrastPairs.length > 0) {
        this.rebuildContrastLiveMap();
      } else if (this.stills.length > 0) {
        this.stillLiveUrls = this.buildStillLiveUrls(this.stills);
      }
    }, 4400);
  }

  private actorMotionBeat(urls: string[], works: string[]): string[] {
    const result: string[] = [];
    const indices: number[] = [];
    const seen: string[] = [];
    const keys: string[] = [];
    for (let i = 0; i < urls.length; i++) {
      result.push('');
      if (urls[i].length > 0 && seen.indexOf(urls[i]) < 0 && keys.indexOf(works[i]) < 0) {
        seen.push(urls[i]);
        keys.push(works[i]);
        indices.push(i);
      }
    }
    if (indices.length === 0 || (indices.length === 1 && this.wallBeat % 3 === 2)) {
      return result;
    }
    const idx: number = indices[Math.floor(this.wallBeat / 2) % indices.length];
    result[idx] = urls[idx];
    return result;
  }

  private canPlayStillsLive(): boolean {
    return this.pageActive && !this.isReducedMotion() &&
      !this.showPhotoWall && !this.showAddPhoto &&
      this.activeOutfit === undefined && !this.zoomOn;
  }

  private actorInitial(): string {
    const raw: string = this.data.name.trim().length > 0 ? this.data.name.trim() : this.pendingName.trim();
    return raw.length > 0 ? raw.substring(0, 1) : '?';
  }

  private livePortraitUrl(): string {
    return typeof this.data.live_portrait === 'string' ? this.data.live_portrait.trim() : '';
  }

  private canGenerateLivePortrait(): boolean {
    return this.data.can_generate_live_portrait === true;
  }

  private hasLivePortraitEntry(): boolean {
    return this.livePortraitUrl().length > 0 || this.canGenerateLivePortrait();
  }

  private shouldShowLivePortrait(): boolean {
    const liveUrl: string = this.livePortraitUrl();
    return liveUrl.length > 0 &&
      this.livePortraitEnabled &&
      this.livePortraitBrokenUrl !== liveUrl &&
      this.heroVisible &&
      this.pageActive &&
      !this.isReducedMotion() &&
      !this.showPhotoWall &&
      !this.showAddPhoto &&
      this.activeOutfit === undefined &&
      !this.zoomOn;
  }

  private isLiveTaskActiveState(state: LivePortraitTaskState): boolean {
    return state === 'pending' || state === 'running';
  }

  private isLiveTaskActive(): boolean {
    return this.isLiveTaskActiveState(this.liveTaskState);
  }

  private normalizeLiveTaskState(raw: string | undefined): LivePortraitTaskState | undefined {
    if (typeof raw !== 'string') {
      return undefined;
    }
    const s: string = raw.trim().toLowerCase();
    if (s === 'idle') {
      return 'idle';
    }
    if (s === 'pending') {
      return 'pending';
    }
    if (s === 'running') {
      return 'running';
    }
    if (s === 'paused') {
      return 'paused';
    }
    if (s === 'stopped') {
      return 'stopped';
    }
    if (s === 'changed') {
      return 'changed';
    }
    if (s === 'miss') {
      return 'miss';
    }
    if (s === 'error') {
      return 'error';
    }
    if (s === 'full') {
      return 'full';
    }
    if (s === 'ready') {
      return 'ready';
    }
    return undefined;
  }

  private stopLivePoll(): void {
    if (this.livePollTimer >= 0) {
      clearTimeout(this.livePollTimer);
      this.livePollTimer = -1;
    }
  }

  private resetLiveTaskState(): void {
    this.stopLivePoll();
    this.liveTaskRequest++;
    this.liveRefreshRequest++;
    this.liveTaskInFlight = false;
    this.liveTaskBusy = false;
    this.liveTaskChecking = false;
    this.liveTaskState = 'idle';
    this.liveTaskMessage = '';
    this.liveTaskNotice = '';
    this.liveTaskCompletedInSession = false;
    this.liveTaskStartFailed = false;
    this.liveTaskChecked = 0;
    this.liveTaskFrames = 0;
    this.liveTaskUserRequested = false;
    this.liveTaskRegenerate = false;
    this.liveTaskInitKey = '';
    this.liveTaskSyncedKey = '';
  }

  private scheduleLivePoll(): void {
    this.stopLivePoll();
    if (this.destroyed || !this.pageActive || !this.canGenerateLivePortrait() || !this.isLiveTaskActive()) {
      return;
    }
    this.livePollTimer = setTimeout(() => {
      this.livePollTimer = -1;
      if (this.destroyed || !this.pageActive || !this.canGenerateLivePortrait() || !this.isLiveTaskActive()) {
        return;
      }
      this.queryLivePortraitTask('poll');
    }, LIVE_PORTRAIT_POLL_MS);
  }

  private liveTaskDefaultMessage(state: LivePortraitTaskState): string {
    if (state === 'pending') {
      return '已加入后台队列，等待开始制作动态肖像…';
    }
    if (state === 'running') {
      return '正在后台从本地作品中挑选画面，请稍候…';
    }
    if (state === 'paused') {
      return '动态肖像制作已暂停，可随时继续或停止。';
    }
    if (state === 'stopped') {
      return '动态肖像制作已停止，可点击重试重新开始。';
    }
    if (state === 'changed') {
      return '制作期间已手动更换头像，已保留当前选择。';
    }
    if (state === 'miss') {
      return '已遍历多轮本地作品，暂未找到合适的动态画面，可稍后重试。';
    }
    if (state === 'error') {
      return '动态肖像制作未能完成，可点击重试。';
    }
    if (state === 'full') {
      return '后台队列已满，暂未入队，请稍后重试。';
    }
    if (state === 'ready') {
      return '动态肖像已制作完成。';
    }
    return '';
  }

  private liveTaskDisplayMessage(): string {
    if (this.liveTaskMessage.length > 0) {
      return this.liveTaskMessage;
    }
    const base: string = this.liveTaskDefaultMessage(this.liveTaskState);
    if (base.length > 0 && (this.liveTaskChecked > 0 || this.liveTaskFrames > 0)) {
      return `${base}（已检查 ${this.liveTaskChecked} 部作品，采样 ${this.liveTaskFrames} 帧）`;
    }
    return base;
  }

  private liveTaskBadgeLabel(): string {
    if (this.liveTaskState === 'pending') {
      return '排队中';
    }
    if (this.liveTaskState === 'running') {
      return '制作中';
    }
    if (this.liveTaskState === 'paused') {
      return '已暂停';
    }
    if (this.liveTaskState === 'stopped') {
      return '已停止';
    }
    if (this.liveTaskState === 'changed') {
      return '已手选';
    }
    if (this.liveTaskState === 'miss') {
      return '未命中';
    }
    if (this.liveTaskState === 'error') {
      return '制作失败';
    }
    if (this.liveTaskState === 'full') {
      return '队列已满';
    }
    if (this.liveTaskState === 'ready') {
      return '已完成';
    }
    return '动态肖像';
  }

  private shouldShowLiveTaskBar(): boolean {
    if (!this.canGenerateLivePortrait()) {
      return false;
    }
    if (this.liveTaskNotice.length > 0) {
      return true;
    }
    if (this.liveTaskState === 'idle') {
      return false;
    }
    if (this.liveTaskState === 'ready') {
      return this.liveTaskCompletedInSession;
    }
    return true;
  }

  private canPauseLiveTask(): boolean {
    return this.isLiveTaskActive();
  }

  private canResumeLiveTask(): boolean {
    return this.liveTaskState === 'paused';
  }

  private canStopLiveTask(): boolean {
    return this.isLiveTaskActive() || this.liveTaskState === 'paused';
  }

  private canRetryLiveTask(): boolean {
    return this.liveTaskState === 'stopped' ||
      this.liveTaskState === 'changed' ||
      this.liveTaskState === 'miss' ||
      this.liveTaskState === 'error' ||
      this.liveTaskState === 'full' ||
      (this.liveTaskState === 'idle' && this.liveTaskStartFailed);
  }

  private livePortraitChipLabel(): string {
    if (this.liveTaskBusy) {
      return '处理中…';
    }
    if (this.canGenerateLivePortrait()) {
      if (this.liveTaskState === 'pending') {
        return '排队中…';
      }
      if (this.liveTaskState === 'running') {
        return '生成中…';
      }
      if (this.liveTaskState === 'paused') {
        return '已暂停';
      }
    }
    if (this.shouldShowLivePortrait()) {
      return '动态中';
    }
    return '动态肖像';
  }

  private showTimedToast(msg: string, ms: number = 2400): void {
    if (this.destroyed) {
      return;
    }
    if (this.toastTimer >= 0) {
      clearTimeout(this.toastTimer);
      this.toastTimer = -1;
    }
    this.toast = msg;
    this.toastTimer = setTimeout(() => {
      this.toastTimer = -1;
      if (!this.destroyed && this.toast === msg) {
        this.toast = '';
      }
    }, ms);
  }

  private cloneDetailPortrait(
    src: ActorDetail,
    avatar: string,
    livePortrait: string,
    canGenerate: boolean
  ): ActorDetail {
    const copy: ActorDetail = safeActorDetail(src);
    copy.avatar = avatar;
    copy.live_portrait = livePortrait;
    copy.can_generate_live_portrait = canGenerate;
    return copy;
  }

  private isLiveRequestCurrent(requestId: number, targetActorId: number, session: AccountSession): boolean {
    return !this.destroyed &&
      requestId === this.livePortraitRequest &&
      targetActorId === this.actorId &&
      Store.I.isSessionCurrent(session);
  }

  private isLiveTaskQueryCurrent(pollId: number, targetActorId: number, session: AccountSession): boolean {
    return !this.destroyed &&
      pollId === this.liveTaskRequest &&
      targetActorId === this.actorId &&
      Store.I.isSessionCurrent(session);
  }

  private isLiveRefreshCurrent(refreshId: number, targetActorId: number, session: AccountSession): boolean {
    return !this.destroyed &&
      refreshId === this.liveRefreshRequest &&
      targetActorId === this.actorId &&
      Store.I.isSessionCurrent(session);
  }

  private parseLiveTaskResp(text: string): LivePortraitResp | undefined {
    const trimmed: string = text.trim();
    if (trimmed.length === 0) {
      return undefined;
    }
    try {
      const parsed: LivePortraitResp = JSON.parse(trimmed) as LivePortraitResp;
      if (parsed === undefined || parsed === null) {
        return undefined;
      }
      return parsed;
    } catch (_e) {
      return undefined;
    }
  }

  private pickRespMessage(resp: LivePortraitResp, fallback: string): string {
    if (typeof resp.message === 'string' && resp.message.trim().length > 0) {
      return resp.message.trim();
    }
    if (typeof resp.error === 'string' && resp.error.trim().length > 0) {
      return resp.error.trim();
    }
    if (typeof resp.detail === 'string' && resp.detail.trim().length > 0) {
      return resp.detail.trim();
    }
    return fallback;
  }

  private extractLiveError(err: Object, fallback: string): string {
    if (err instanceof HttpError) {
      if (err.code === -1) {
        return '连接超时，已保留当前资料与状态，请检查与服务器的连接后再试。';
      }
      if (err.code === 401 || err.code === 403) {
        return '当前账号无法使用这些本地作品，请检查登录状态和片库权限。';
      }
      if (err.code === 404) {
        return '当前服务端暂不支持后台动态肖像任务。';
      }
    }
    return fallback;
  }

  private toggleLivePortraitMode(): void {
    if (this.shouldShowLivePortrait()) {
      this.livePortraitEnabled = false;
      this.livePortraitReadyUrl = '';
      return;
    }
    if (this.livePortraitUrl().length === 0) {
      return;
    }
    if (this.isReducedMotion()) {
      this.showTimedToast('系统已开启减弱动态，保持静态显示');
      return;
    }
    this.livePortraitBrokenUrl = '';
    this.livePortraitReadyUrl = '';
    this.livePortraitEnabled = true;
  }

  private openLivePortraitSheet(): void {
    if (!this.hasLivePortraitEntry()) {
      return;
    }
    const hasLive: boolean = this.livePortraitUrl().length > 0;
    const canGen: boolean = this.canGenerateLivePortrait();
    const showingLive: boolean = this.shouldShowLivePortrait();
    const sheets: SheetInfo[] = [];
    const id: number = this.actorId;
    const session: AccountSession = Store.I.captureSession();
    const request: number = this.livePortraitRequest;
    if (hasLive) {
      sheets.push({
        title: showingLive ? '切为静态' : '显示动态',
        action: () => {
          if (this.isLiveRequestCurrent(request, id, session)) {
            this.toggleLivePortraitMode();
          }
        }
      });
    }
    if (canGen && !this.liveTaskBusy) {
      if (this.isLiveTaskActive()) {
        sheets.push({
          title: '暂停制作',
          action: () => {
            if (this.isLiveRequestCurrent(request, id, session)) {
              this.controlLivePortraitTask('pause');
            }
          }
        });
        sheets.push({
          title: '停止制作',
          action: () => {
            if (this.isLiveRequestCurrent(request, id, session)) {
              this.controlLivePortraitTask('stop');
            }
          }
        });
        sheets.push({
          title: '刷新进度',
          action: () => {
            if (this.isLiveRequestCurrent(request, id, session)) {
              this.queryLivePortraitTask('manual');
            }
          }
        });
      } else if (this.liveTaskState === 'paused') {
        sheets.push({
          title: '继续制作',
          action: () => {
            if (this.isLiveRequestCurrent(request, id, session)) {
              this.controlLivePortraitTask('resume');
            }
          }
        });
        sheets.push({
          title: '停止制作',
          action: () => {
            if (this.isLiveRequestCurrent(request, id, session)) {
              this.controlLivePortraitTask('stop');
            }
          }
        });
      } else {
        const retryLabel: string = this.canRetryLiveTask()
          ? (hasLive ? '重试换一帧' : '重试生成动态肖像')
          : (hasLive ? '使用本地作品换一帧' : '使用本地作品生成动态肖像');
        sheets.push({
          title: retryLabel,
          action: () => {
            if (this.isLiveRequestCurrent(request, id, session)) {
              this.startLivePortraitTask(hasLive);
            }
          }
        });
        if (this.liveTaskNotice.length > 0) {
          sheets.push({
            title: '重试查询状态',
            action: () => {
              if (this.isLiveRequestCurrent(request, id, session)) {
                this.queryLivePortraitTask('manual');
              }
            }
          });
        }
      }
    }
    if (sheets.length === 0) {
      if (this.liveTaskBusy) {
        this.showTimedToast('正在提交动态肖像操作，请稍候…');
      }
      return;
    }
    let msg: string = '选择动态肖像操作';
    if (this.liveTaskNotice.length > 0) {
      msg = this.liveTaskNotice;
    } else if (this.shouldShowLiveTaskBar() && this.liveTaskDisplayMessage().length > 0) {
      msg = this.liveTaskDisplayMessage();
    } else if (hasLive && this.isReducedMotion()) {
      msg = '系统已开启减弱动态，当前保持静态展示';
    }
    this.getUIContext().showActionSheet({
      title: '动态肖像',
      message: msg,
      autoCancel: true,
      confirm: {
        value: '取消',
        action: () => {}
      },
      sheets: sheets
    });
  }

  private async refreshPortraitFields(
    targetActorId: number,
    session: AccountSession,
    refreshId: number,
    activateLive: boolean,
    regenerateHint: boolean,
    fromReady: boolean
  ): Promise<void> {
    const detailUrl: string = `${Store.I.user}/api/user/actors/${targetActorId}`;
    try {
      const text: string = await httpGet(detailUrl, Store.I.token);
      if (!this.isLiveRefreshCurrent(refreshId, targetActorId, session)) {
        return;
      }
      const fresh: ActorDetail = safeActorDetail(JSON.parse(text) as ActorDetail);
      const prevAvatar: string = this.data.avatar;
      const prevLive: string = this.livePortraitUrl();
      const prevCanGen: boolean = this.canGenerateLivePortrait();
      const wasShowingLive: boolean = this.shouldShowLivePortrait();
      const nextLive: string = typeof fresh.live_portrait === 'string' ? fresh.live_portrait.trim() : '';
      const freshAvatar: string = fresh.avatar.trim();
      const nextAvatar: string = freshAvatar.length > 0 && freshAvatar !== nextLive
        ? freshAvatar : prevAvatar;
      const nextCanGen: boolean = fresh.can_generate_live_portrait === true;
      const avatarChanged: boolean = nextAvatar !== prevAvatar;
      const liveChanged: boolean = nextLive !== prevLive;
      const canGenChanged: boolean = nextCanGen !== prevCanGen;
      if (avatarChanged) {
        this.avatarBrokenUrl = '';
        portraitChanged(targetActorId, nextAvatar);
      }
      if (liveChanged) {
        this.livePortraitBrokenUrl = '';
        this.livePortraitReadyUrl = '';
        if (nextLive.length === 0) {
          this.livePortraitEnabled = false;
        }
      }
      if (avatarChanged || liveChanged || canGenChanged) {
        this.data = this.cloneDetailPortrait(this.data, nextAvatar, nextLive, nextCanGen);
        cachePut(this.detailCacheKey(targetActorId, session), JSON.stringify(this.data), 1800000);
      }
      if (!nextCanGen) {
        this.resetLiveTaskState();
        return;
      }
      if (activateLive) {
        if (nextLive.length > 0) {
          this.liveTaskNotice = '';
          this.livePortraitBrokenUrl = '';
          if (liveChanged || !wasShowingLive) {
            this.livePortraitReadyUrl = '';
          }
          this.livePortraitEnabled = true;
          if (this.isReducedMotion()) {
            this.showTimedToast(regenerateHint
              ? '已换一帧（减弱动态已开启，保持静态显示）'
              : '动态肖像已生成（减弱动态已开启，保持静态显示）');
          } else {
            this.showTimedToast(regenerateHint ? '已换取新的动态肖像片段' : '动态肖像已生成');
          }
        } else if (fromReady) {
          this.liveTaskSyncedKey = '';
          this.liveTaskNotice = '后台任务已结束，但暂未获取到新的动态肖像，请稍后重试查询。';
        }
      } else {
        this.liveTaskNotice = '';
      }
    } catch (_ignored) {
      if (!this.isLiveRefreshCurrent(refreshId, targetActorId, session)) {
        return;
      }
      this.liveTaskSyncedKey = '';
      if (activateLive) {
        this.liveTaskUserRequested = true;
      }
      if (fromReady || activateLive) {
        this.liveTaskNotice = '动态肖像已就绪，但暂时未能刷新最新画面，已保留当前头像，可点击重试查询。';
      } else {
        this.liveTaskNotice = '头像状态已更新，但暂时未能刷新最新资料，已保留当前头像，可点击重试查询。';
      }
    }
  }

  private applyLiveTaskResponse(
    resp: LivePortraitResp,
    targetActorId: number,
    session: AccountSession,
    trigger: LiveTaskTrigger,
    regenerateHint: boolean,
    controlAction: LivePortraitTaskAction | undefined
  ): void {
    if (typeof resp.actor_id === 'number' && isFinite(resp.actor_id)) {
      const respActorId: number = Math.trunc(resp.actor_id);
      if (respActorId > 0 && respActorId !== targetActorId) {
        return;
      }
    }
    // The synchronous service predates the status route. A non-empty returned
    // portrait is evidence of completion. Never repeat the POST.
    const immediate: boolean = trigger === 'start' && !resp.state && resp.ok === true &&
      typeof resp.live_portrait === 'string' && resp.live_portrait.trim().length > 0;
    const nextState: LivePortraitTaskState | undefined = immediate ? 'ready' : this.normalizeLiveTaskState(resp.state);
    if (nextState === undefined) {
      this.stopLivePoll();
      if (trigger !== 'initial') {
        this.liveTaskNotice = this.pickRespMessage(resp, '暂时无法识别最新进度，已保留当前状态，请稍后重试。');
      }
      return;
    }
    const prevState: LivePortraitTaskState = this.liveTaskState;
    const respOk: boolean = resp.ok === true;
    const msg: string = typeof resp.message === 'string' ? resp.message.trim() : '';
    const nextUpdated: number = typeof resp.updated === 'number' && isFinite(resp.updated)
      ? Math.trunc(resp.updated) : 0;
    const nextAuto: boolean = resp.auto === true;
    const nextChecked: number = typeof resp.checked === 'number' && isFinite(resp.checked)
      ? Math.max(0, Math.trunc(resp.checked)) : 0;
    const nextFrames: number = typeof resp.frames === 'number' && isFinite(resp.frames)
      ? Math.max(0, Math.trunc(resp.frames)) : 0;

    this.liveTaskState = nextState;
    this.liveTaskMessage = msg;
    this.liveTaskChecked = nextChecked;
    this.liveTaskFrames = nextFrames;
    this.liveTaskNotice = '';
    this.liveTaskStartFailed = false;

    if (trigger === 'start') {
      if (respOk && !nextAuto && (nextState === 'pending' || nextState === 'running' || nextState === 'ready')) {
        this.liveTaskUserRequested = true;
        this.liveTaskRegenerate = regenerateHint;
        this.liveTaskCompletedInSession = false;
      } else {
        this.liveTaskUserRequested = false;
      }
    } else if (trigger === 'control') {
      if (controlAction === 'resume' && respOk && !nextAuto &&
        (nextState === 'pending' || nextState === 'running' || nextState === 'ready')) {
        this.liveTaskCompletedInSession = false;
      } else if (controlAction === 'stop' || nextState === 'idle' || nextState === 'stopped' ||
        nextState === 'changed' || nextState === 'miss' || nextState === 'error' || nextState === 'full') {
        this.liveTaskUserRequested = false;
      }
    } else if (nextState === 'idle' || nextState === 'stopped' || nextState === 'changed' ||
      nextState === 'miss' || nextState === 'error' || nextState === 'full') {
      this.liveTaskUserRequested = false;
    }

    if (this.isLiveTaskActiveState(nextState)) {
      this.liveTaskCompletedInSession = false;
      this.scheduleLivePoll();
      return;
    }

    this.stopLivePoll();

    if (nextState === 'ready' || nextState === 'changed') {
      const syncKey: string = `${nextState}:${nextUpdated}:${targetActorId}`;
      const transitionedFromActive: boolean = this.isLiveTaskActiveState(prevState);
      const isMyReady: boolean = nextState === 'ready' && this.liveTaskUserRequested && !nextAuto;
      const regenForToast: boolean = this.liveTaskRegenerate;
      if (isMyReady || (nextState === 'ready' && transitionedFromActive)) {
        this.liveTaskCompletedInSession = true;
      }
      this.liveTaskUserRequested = false;
      if (trigger === 'initial') {
        this.liveTaskSyncedKey = syncKey;
        if (nextState === 'ready' && this.livePortraitUrl().length === 0) {
          const refreshId: number = ++this.liveRefreshRequest;
          this.refreshPortraitFields(targetActorId, session, refreshId, false, false, true);
        }
      } else if (syncKey !== this.liveTaskSyncedKey || transitionedFromActive || isMyReady || trigger === 'manual') {
        this.liveTaskSyncedKey = syncKey;
        const refreshId: number = ++this.liveRefreshRequest;
        this.refreshPortraitFields(
          targetActorId, session, refreshId, isMyReady, regenForToast, nextState === 'ready'
        );
      }
      return;
    }

    if (nextState === 'idle') {
      if (!respOk && (trigger === 'start' || trigger === 'control')) {
        if (trigger === 'start') {
          this.liveTaskStartFailed = true;
        }
        this.liveTaskNotice = msg.length > 0 ? msg : '操作未能完成，请稍后重试。';
      } else if (trigger === 'control' && controlAction === 'stop' && respOk) {
        this.showTimedToast(msg.length > 0 ? msg : '已停止动态肖像制作');
      }
    }
  }

  private async queryLivePortraitTask(trigger: LiveTaskTrigger): Promise<void> {
    if (this.destroyed || this.actorId <= 0 || !this.canGenerateLivePortrait()) {
      return;
    }
    if (this.liveTaskInFlight || this.liveTaskBusy) {
      return;
    }
    if (trigger === 'poll' && (!this.pageActive || !this.isLiveTaskActive())) {
      return;
    }
    this.stopLivePoll();
    const targetActorId: number = this.actorId;
    const session: AccountSession = Store.I.captureSession();
    const pollId: number = ++this.liveTaskRequest;
    this.liveTaskInFlight = true;
    this.liveTaskChecking = true;
    try {
      const url: string = `${Store.I.user}/api/user/actors/${targetActorId}/live-portrait/task`;
      const text: string = await httpGet(url, Store.I.token);
      if (!this.isLiveTaskQueryCurrent(pollId, targetActorId, session)) {
        return;
      }
      const resp: LivePortraitResp | undefined = this.parseLiveTaskResp(text);
      if (resp === undefined) {
        if (trigger !== 'initial') {
          this.liveTaskNotice = '暂时无法获取最新进度，已保留之前状态，可点击重试查询。';
        }
        return;
      }
      this.applyLiveTaskResponse(resp, targetActorId, session, trigger, this.liveTaskRegenerate, undefined);
    } catch (err) {
      if (!this.isLiveTaskQueryCurrent(pollId, targetActorId, session)) {
        return;
      }
      this.stopLivePoll();
      const e: Object = err as Object;
      if (trigger === 'initial' && e instanceof HttpError && e.code === 404) {
        return;
      }
      this.liveTaskNotice = this.extractLiveError(e, '暂时无法获取最新进度，已保留当前头像与状态，可点击重试查询。');
    } finally {
      if (!this.destroyed && pollId === this.liveTaskRequest) {
        this.liveTaskInFlight = false;
        this.liveTaskChecking = false;
      }
    }
  }

  private async startLivePortraitTask(regenerate: boolean): Promise<void> {
    if (this.destroyed || this.actorId <= 0 || !this.canGenerateLivePortrait() || this.liveTaskBusy) {
      return;
    }
    this.stopLivePoll();
    const targetActorId: number = this.actorId;
    const session: AccountSession = Store.I.captureSession();
    const requestId: number = ++this.livePortraitRequest;
    this.liveTaskRequest++;
    this.liveRefreshRequest++;
    this.liveTaskInFlight = false;
    this.liveTaskChecking = false;
    this.liveTaskBusy = true;
    this.liveTaskNotice = '';
    this.liveTaskStartFailed = false;
    try {
      const url: string = `${Store.I.user}/api/user/actors/${targetActorId}/live-portrait`;
      const body: LivePortraitStartBody = { background: true, regenerate: regenerate };
      const text: string = await httpPost(url, Store.I.token, JSON.stringify(body));
      if (!this.isLiveRequestCurrent(requestId, targetActorId, session)) {
        return;
      }
      const resp: LivePortraitResp | undefined = this.parseLiveTaskResp(text);
      if (resp === undefined) {
        this.liveTaskStartFailed = true;
        this.liveTaskNotice = '暂时未能启动动态肖像制作，已保留当前头像与状态，请稍后重试。';
        return;
      }
      this.applyLiveTaskResponse(resp, targetActorId, session, 'start', regenerate, undefined);
    } catch (err) {
      if (!this.isLiveRequestCurrent(requestId, targetActorId, session)) {
        return;
      }
      this.liveTaskStartFailed = true;
      this.liveTaskNotice = this.extractLiveError(
        err as Object, '暂时未能启动动态肖像制作，已保留当前头像与状态，请稍后重试。'
      );
    } finally {
      if (!this.destroyed && requestId === this.livePortraitRequest) {
        this.liveTaskBusy = false;
      }
    }
  }

  private async controlLivePortraitTask(action: LivePortraitTaskAction): Promise<void> {
    if (this.destroyed || this.actorId <= 0 || !this.canGenerateLivePortrait() || this.liveTaskBusy) {
      return;
    }
    this.stopLivePoll();
    const targetActorId: number = this.actorId;
    const session: AccountSession = Store.I.captureSession();
    const requestId: number = ++this.livePortraitRequest;
    this.liveTaskRequest++;
    this.liveTaskInFlight = false;
    this.liveTaskChecking = false;
    this.liveTaskBusy = true;
    this.liveTaskNotice = '';
    this.liveTaskStartFailed = false;
    try {
      const url: string = `${Store.I.user}/api/user/actors/${targetActorId}/live-portrait/task`;
      const body: LivePortraitTaskActionBody = { action: action };
      const text: string = await httpPost(url, Store.I.token, JSON.stringify(body));
      if (!this.isLiveRequestCurrent(requestId, targetActorId, session)) {
        return;
      }
      const resp: LivePortraitResp | undefined = this.parseLiveTaskResp(text);
      if (resp === undefined) {
        this.liveTaskNotice = '操作暂时未能确认，已保留当前状态，可点击重试查询。';
        return;
      }
      this.applyLiveTaskResponse(resp, targetActorId, session, 'control', this.liveTaskRegenerate, action);
    } catch (err) {
      if (!this.isLiveRequestCurrent(requestId, targetActorId, session)) {
        return;
      }
      this.liveTaskNotice = this.extractLiveError(
        err as Object, '操作未能送达服务器，已保留当前状态，可点击重试查询。'
      );
    } finally {
      if (!this.destroyed && requestId === this.livePortraitRequest) {
        this.liveTaskBusy = false;
      }
    }
  }

  private pickLiveUrl(liveWide: string | undefined, liveCover: string | undefined): string {
    const wide: string = typeof liveWide === 'string' ? liveWide.trim() : '';
    if (wide.length > 0) {
      return wide;
    }
    const cover: string = typeof liveCover === 'string' ? liveCover.trim() : '';
    return cover;
  }

  private contrastWorkKey(pair: ContrastPair): string {
    if (pair.metadata_id > 0) {
      return `m:${pair.metadata_id}`;
    }
    if (pair.number.length > 0) {
      return `n:${pair.number}`;
    }
    return `p:${pair.id}`;
  }

  private rebuildContrastLiveMap(): void {
    const urls: string[] = [];
    const works: string[] = [];
    for (let i = 0; i < this.contrastPairs.length; i++) {
      const pair: ContrastPair = this.contrastPairs[i];
      urls.push(this.pickLiveUrl(pair.live_cover_wide, pair.live_cover));
      works.push(this.contrastWorkKey(pair));
    }
    const spaced: string[] = this.actorMotionBeat(urls, works);
    const next: Record<string, string> = {};
    for (let i = 0; i < spaced.length; i++) {
      if (spaced[i].length > 0) {
        next[this.contrastPairs[i].id] = spaced[i];
      }
    }
    this.contrastLiveMap = next;
  }

  private contrastLiveUrl(pairId: string): string {
    const u: string | undefined = this.contrastLiveMap[pairId];
    return u !== undefined ? u : '';
  }

  private safeContrastPairs(raw: ContrastPair[]): ContrastPair[] {
    const out: ContrastPair[] = [];
    if (!Array.isArray(raw)) {
      return out;
    }
    for (let i = 0; i < raw.length; i++) {
      const p: ContrastPair = raw[i];
      if (p === undefined || p === null) {
        continue;
      }
      const id: string = typeof p.id === 'string' ? p.id.trim() : '';
      const front: string = typeof p.front === 'string' ? p.front.trim() : '';
      const back: string = typeof p.back === 'string' ? p.back.trim() : '';
      if (id.length === 0 || front.length === 0 || back.length === 0) {
        continue;
      }
      const item: ContrastPair = {
        id: this.contrastRequest.toString() + '-' + id,
        front: front,
        back: back,
        ratio: typeof p.ratio === 'number' && isFinite(p.ratio) ? p.ratio : 0,
        front_source: typeof p.front_source === 'string' ? p.front_source : '',
        metadata_id: typeof p.metadata_id === 'number' && isFinite(p.metadata_id) ? Math.trunc(p.metadata_id) : 0,
        number: typeof p.number === 'string' ? p.number : '',
        title: typeof p.title === 'string' ? p.title : ''
      };
      if (typeof p.back_ratio === 'number' && isFinite(p.back_ratio) && p.back_ratio > 0) {
        item.back_ratio = p.back_ratio;
      }
      const liveWide: string = typeof p.live_cover_wide === 'string' ? p.live_cover_wide.trim() : '';
      if (liveWide.length > 0) {
        item.live_cover_wide = liveWide;
      }
      const liveCover: string = typeof p.live_cover === 'string' ? p.live_cover.trim() : '';
      if (liveCover.length > 0) {
        item.live_cover = liveCover;
      }
      out.push(item);
    }
    return out;
  }

  private buildStillLiveUrls(list: ActorStill[]): string[] {
    const urls: string[] = [];
    const works: string[] = [];
    for (let i = 0; i < list.length; i++) {
      const item: ActorStill = list[i];
      urls.push(this.pickLiveUrl(item.live_cover_wide, item.live_cover));
      works.push(item.id.toString());
    }
    return this.actorMotionBeat(urls, works);
  }

  private syncStillView(slice: ActorStill[]): void {
    const urls: string[] = [];
    const ratios: number[] = [];
    for (let i = 0; i < slice.length; i++) {
      urls.push(slice[i].url);
      ratios.push(slice[i].ratio);
    }
    this.wallBeat = 0;
    this.stills = slice;
    this.stillUrls = urls;
    this.stillRatios = ratios;
    this.stillLiveUrls = this.buildStillLiveUrls(slice);
  }

  /** 把池子里从 start 开始的 STILL_COUNT 张摆上来（不足就少摆几张）。 */
  private showSlice(start: number): void {
    const end: number = Math.min(this.pool.length, start + STILL_COUNT);
    if (start >= end) {
      return;
    }
    this.syncStillView(this.pool.slice(start, end));
  }

  private removeStill(badUrl: string): void {
    if (badUrl.length === 0) {
      return;
    }
    const nextStills: ActorStill[] = [];
    let removedVisible: boolean = false;
    for (let i = 0; i < this.stills.length; i++) {
      if (this.stills[i].url === badUrl) {
        removedVisible = true;
      } else {
        nextStills.push(this.stills[i]);
      }
    }
    const nextPool: ActorStill[] = [];
    const nextPoolRatios: number[] = [];
    let removedBeforeCursor: number = 0;
    for (let i = 0; i < this.pool.length; i++) {
      if (this.pool[i].url === badUrl) {
        if (i < this.poolCursor) {
          removedBeforeCursor += 1;
        }
      } else {
        nextPool.push(this.pool[i]);
        nextPoolRatios.push(this.pool[i].ratio);
      }
    }
    this.pool = nextPool;
    this.poolRatios = nextPoolRatios;
    this.poolCursor = Math.max(0, this.poolCursor - removedBeforeCursor);
    if (!removedVisible) {
      return;
    }
    if (nextStills.length === 0 && this.poolCursor < this.pool.length) {
      this.showSlice(this.poolCursor);
      this.poolCursor += STILL_COUNT;
      return;
    }
    this.syncStillView(nextStills);
  }

  private removeContrastPair(pairId: string): void {
    if (pairId.length === 0) {
      return;
    }
    const next: ContrastPair[] = [];
    let removed: boolean = false;
    for (let i = 0; i < this.contrastPairs.length; i++) {
      if (this.contrastPairs[i].id === pairId) {
        removed = true;
      } else {
        next.push(this.contrastPairs[i]);
      }
    }
    if (!removed) {
      return;
    }
    this.contrastPairs = next;
    this.rebuildContrastLiveMap();
    if (this.contrastPairs.length === 0 && !this.contrastFallback) {
      this.contrastFallback = true;
      this.loadStills();
    }
  }

  /**
   * 点剧照：只做两件事 —— 预取详情、带着图片地址跳过去。
   *
   * 「从中心放大铺满 → 扩散淡出」整套动效搬到详情页内部做，
   * 这样淡出的时候下面已经是渲染好的详情页，不会先露出演员页，
   * 也不会再叠一层系统的左滑转场。
   */
  private openStill(x: ActorStill): void {
    const p: DetailParams = { id: x.id, heroUrl: x.url };
    this.fetchDetail(x.id);
    router.pushUrl({ url: 'pages/DetailPage', params: p });
  }

  private async fetchDetail(id: number): Promise<void> {
    try {
      const text: string = await httpGet(`${Store.I.user}/api/user/item/${id}`, Store.I.token);
      Store.I.cacheDetail(safeDetail(JSON.parse(text) as ItemDetail));
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] prefetch detail: ${e.code} ${e.message}`);
    }
  }

  /** 从相册选一张图上传入库（base64 走 JSON，服务端落本地写真目录）。 */
  private async pickPhoto(): Promise<void> {
    if (this.addingPhoto) {
      return;
    }
    try {
      const picker: photoAccessHelper.PhotoViewPicker = new photoAccessHelper.PhotoViewPicker();
      const picked: photoAccessHelper.PhotoSelectResult = await picker.select({
        MIMEType: photoAccessHelper.PhotoViewMIMETypes.IMAGE_TYPE,
        maxSelectNumber: 1
      });
      if (picked.photoUris.length === 0) {
        return;
      }
      const uri: string = picked.photoUris[0];
      const file = fileIo.openSync(uri, fileIo.OpenMode.READ_ONLY);
      const stat = fileIo.statSync(file.fd);
      if (stat.size > 12 * 1024 * 1024) {
        fileIo.closeSync(file);
        this.toast = '图片太大（上限 12MB）';
        return;
      }
      const buf: ArrayBuffer = new ArrayBuffer(stat.size);
      fileIo.readSync(file.fd, buf);
      fileIo.closeSync(file);

      this.addingPhoto = true;
      const helper: util.Base64Helper = new util.Base64Helper();
      const b64: string = helper.encodeToStringSync(new Uint8Array(buf));
      let ext: string = 'jpg';
      const low: string = uri.toLowerCase();
      if (low.indexOf('.png') >= 0) {
        ext = 'png';
      } else if (low.indexOf('.webp') >= 0) {
        ext = 'webp';
      }
      await httpPost(`${Store.I.user}/api/user/actors/${this.actorId}/gallery/upload`, Store.I.token,
        JSON.stringify({ data: b64, ext: ext }));
      this.showAddPhoto = false;
      await this.load();
      this.toast = '已加入写真库';
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] pick photo: ${e.code} ${e.message}`);
      this.toast = '上传失败';
    }
    this.addingPhoto = false;
    setTimeout(() => {
      this.clearToast();
    }, 2000);
  }

  /** 从 gfriends 头像库按名字自动补图（服务端下载到本地后入库）。 */
  private async fetchPhotos(): Promise<void> {
    if (this.fetchingPhoto) {
      return;
    }
    this.fetchingPhoto = true;
    this.toast = '正在找图…';
    try {
      const text: string = await httpPost(
        `${Store.I.user}/api/user/actors/${this.actorId}/gallery/fetch`, Store.I.token,
        JSON.stringify({ limit: 8 }));
      const r: FetchResult = JSON.parse(text) as FetchResult;
      await this.load();
      if (r.added > 0) {
        this.toast = `补了 ${r.added} 张写真`;
      } else if (r.note !== undefined && r.note.length > 0) {
        this.toast = r.note;
      } else {
        this.toast = '没有新写真';
      }
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] fetch photo: ${e.code} ${e.message}`);
      this.toast = '抓取失败';
    }
    this.fetchingPhoto = false;
    setTimeout(() => {
      this.clearToast();
    }, 2400);
  }

  private loadSns(): void {
    if (this.actorId <= 0 || !Store.I.ready) {
      return;
    }
    httpGet(`${Store.I.user}/api/user/actors/${this.actorId}/sns`, Store.I.token)
      .then((rawS: string) => {
        const sd = JSON.parse(rawS) as ActorSnsResp;
        this.snsLinks = Array.isArray(sd.links) ? sd.links : [];
      })
      .catch(() => {
        this.snsLinks = [];
      });
  }

  private async loadContrastBox(forceRefresh: boolean = false): Promise<void> {
    if (this.actorId <= 0 || !Store.I.ready) {
      return;
    }
    const session: AccountSession = Store.I.captureSession();
    const requestId: number = ++this.contrastRequest;
    this.contrastLoading = true;
    this.contrastFallback = false;
    this.contrastFlipped = false;
    try {
      const qs: string = forceRefresh ? `count=12&refresh=1&t=${Date.now()}` : 'count=12';
      const raw: string = await httpGet(
        `${Store.I.user}/api/user/actors/${this.actorId}/contrast-box?${qs}`, Store.I.token);
      if (requestId !== this.contrastRequest || !Store.I.isSessionCurrent(session)) {
        return;
      }
      const data = JSON.parse(raw) as ContrastBoxResp;
      this.wallBeat = 0;
      this.contrastPairs = this.safeContrastPairs(data.pairs);
      this.rebuildContrastLiveMap();
    } catch (e) {
      if (requestId !== this.contrastRequest || !Store.I.isSessionCurrent(session)) {
        return;
      }
      this.contrastPairs = [];
      this.contrastLiveMap = {};
    } finally {
      if (requestId === this.contrastRequest) {
        this.contrastLoading = false;
      }
    }
    // 仅当光影双面确实返回 0 组（如老服务端未开视觉扩展）时才回退旧版剧照墙
    if (this.contrastPairs.length === 0) {
      this.contrastFallback = true;
      this.loadStills();
    }
  }

  private async loadWardrobe(): Promise<void> {
    if (this.actorId <= 0 || !Store.I.ready) {
      return;
    }
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/user/actors/${this.actorId}/wardrobe`, Store.I.token);
      const data = JSON.parse(raw) as WardrobeResp;
      const base: WardrobeOutfit[] = Array.isArray(data.outfits) ? data.outfits : [];
      this.wardrobeOutfit = Array.isArray(data.outfit) && data.outfit.length > 0 ? data.outfit : base;
      this.wardrobeLook = Array.isArray(data.look) ? data.look : [];
      this.wardrobeState = Array.isArray(data.state) ? data.state : [];
      this.outfits = this.wardrobeOutfit.length > 0 ? this.wardrobeOutfit
        : (this.wardrobeLook.length > 0 ? this.wardrobeLook : this.wardrobeState);
      if (this.wardrobeOutfit.length > 0) {
        this.wardrobeDim = 'outfit';
      } else if (this.wardrobeLook.length > 0) {
        this.wardrobeDim = 'look';
      } else if (this.wardrobeState.length > 0) {
        this.wardrobeDim = 'state';
      }
    } catch (e) {
      this.outfits = [];
      this.wardrobeOutfit = [];
      this.wardrobeLook = [];
      this.wardrobeState = [];
    }
  }

  private activeWardrobeList(): WardrobeOutfit[] {
    if (this.wardrobeDim === 'look' && this.wardrobeLook.length > 0) {
      return this.wardrobeLook;
    }
    if (this.wardrobeDim === 'state' && this.wardrobeState.length > 0) {
      return this.wardrobeState;
    }
    return this.wardrobeOutfit.length > 0 ? this.wardrobeOutfit : this.outfits;
  }

  private hasAnyWardrobe(): boolean {
    return this.wardrobeOutfit.length > 0 || this.wardrobeLook.length > 0 || this.wardrobeState.length > 0;
  }

  private async loadWardrobePeers(o: WardrobeOutfit): Promise<void> {
    this.wardrobePeers = [];
    const termKey: string = (o.term !== undefined && o.term.length > 0)
      ? o.term
      : ((o.id !== undefined && o.id.length > 0) ? o.id : o.name);
    if (this.actorId <= 0 || termKey.length === 0) {
      return;
    }
    this.wardrobePeersLoading = true;
    try {
      const qs: string = `term=${encodeURIComponent(termKey)}&group=${encodeURIComponent(this.wardrobeDim)}&limit=12`;
      const raw: string = await httpGet(`${Store.I.user}/api/user/actors/${this.actorId}/wardrobe/peers?${qs}`, Store.I.token);
      const parsed: WardrobePeersResp = JSON.parse(raw) as WardrobePeersResp;
      this.wardrobePeers = Array.isArray(parsed.peers) ? parsed.peers
        : (Array.isArray(parsed.items) ? parsed.items : []);
    } catch (_err) {
      this.wardrobePeers = [];
    } finally {
      this.wardrobePeersLoading = false;
    }
  }

  private outfitUniqueFilms(o: WardrobeOutfit): WardrobeStill[] {
    const out: WardrobeStill[] = [];
    const seen: number[] = [];
    for (let i = 0; i < o.stills.length; i++) {
      const s = o.stills[i];
      if (seen.indexOf(s.metadata_id) < 0) {
        seen.push(s.metadata_id);
        out.push(s);
      }
    }
    return out;
  }

  private async loadRadarState(): Promise<void> {
    if (this.actorId <= 0 || !Store.I.ready) {
      return;
    }
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/user/radar/actor/${this.actorId}`, Store.I.token);
      const obj = JSON.parse(raw) as Record<string, Object>;
      this.radarFollow = obj['following'] === true;
      this.radarOwned = Number(obj['owned_count'] || 0);
      this.radarTotal = Number(obj['total_count'] || 0);
    } catch (e) {
      // 静默忽略
    }
  }

  private async toggleRadar(): Promise<void> {
    if (this.actorId <= 0 || this.radarBusy) {
      return;
    }
    this.radarBusy = true;
    const next: boolean = !this.radarFollow;
    this.radarFollow = next;
    try {
      await httpPost(`${Store.I.user}/api/user/radar/follow`, Store.I.token,
        JSON.stringify({ actor_id: this.actorId, follow: next }));
      this.toast = next ? '已加入发售雷达追更（后台开始同步）' : '已取消发售雷达追更';
      setTimeout(() => { this.toast = ''; }, 2000);
    } catch (e) {
      this.radarFollow = !next;
      this.toast = '追更操作失败';
      setTimeout(() => { this.toast = ''; }, 1800);
    }
    this.radarBusy = false;
  }

  /** 收藏 / 取消收藏这位演员：先本地翻状态（点了立刻有反馈），失败再翻回来。 */
  private async toggleFav(): Promise<void> {
    if (this.actorId <= 0 || this.favBusy) {
      return;
    }
    this.favBusy = true;
    const want: boolean = !this.fav;
    this.fav = want;
    try {
      await httpPost(`${Store.I.user}/api/user/actors/${this.actorId}/favorite`, Store.I.token,
        JSON.stringify({ favorite: want }));
      this.toast = want ? '已收藏这位演员' : '已取消收藏';
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] actor favorite: ${e.code} ${e.message}`);
      this.fav = !want;
      this.toast = e.code === 404 ? '服务端还没有这个功能（需 1.3.26+）' : '保存失败，请检查连接';
    }
    this.favBusy = false;
    this.clearToast();
  }

  /** 我给这位演员打的星（0 = 没打）。分类评分走 facets 的通用端点。 */
  @State myStars: number = 0;
  @State starBusy: boolean = false;

  private async rate(stars: number): Promise<void> {
    if (this.actorId <= 0 || this.starBusy) {
      return;
    }
    const want: number = this.myStars === stars ? 0 : stars;
    const before: number = this.myStars;
    this.myStars = want;
    this.starBusy = true;
    try {
      await httpPost(`${Store.I.user}/api/user/facets/actor/${this.actorId}/rating`,
        Store.I.token, JSON.stringify({ stars: want }));
      this.toast = want === 0 ? '已清除评分' : `已打分：${want} 星`;
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] actor rating: ${e.code} ${e.message}`);
      this.myStars = before;
      this.toast = e.code === 404 ? '服务端还不支持演员评分（需 1.3.54+）' : '评分保存失败';
    }
    this.starBusy = false;
    this.clearToast();
  }

  @Builder
  RateRow() {
    // 纵向排：横排时「我的评分 + 五星 + 档位标签」会超过卡片宽度，
    // 卡片就被撑出屏幕边缘（用户报的那个越界）。
    Column({ space: 4 }) {
      Row({ space: 8 }) {
        Text('我的评分')
          .fontSize(12)
          .fontColor(Theme.TEXT_FAINT)
        StarPick({
          score: this.myStars,
          starSize: 20,
          onPick: (n: number) => {
            this.rate(n);
          }
        })
      }
      .width('100%')

      if (this.myStars > 0) {
        Text(rateLabel(this.myStars))
          .fontSize(11)
          .fontColor(rateColor(this.myStars))
          .width('100%')
      }
    }
    .alignItems(HorizontalAlign.Start)
    .width('100%')
    .padding({ top: 2, bottom: 6 })
  }

  private clearToast(): void {
    if (this.toast === '正在找图…') {
      return;
    }
    this.toast = '';
  }

  /** 把一张图片直链收进写真库（服务端会做白名单校验）。 */
  private async addPhoto(): Promise<void> {
    const url: string = this.photoUrl.trim();
    if (url.length === 0 || this.addingPhoto) {
      return;
    }
    this.addingPhoto = true;
    try {
      await httpPost(`${Store.I.user}/api/user/actors/${this.actorId}/gallery`, Store.I.token,
        JSON.stringify({ url: url }));
      this.showAddPhoto = false;
      this.photoUrl = '';
      await this.load();
      this.toast = '已加入写真库';
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] add photo: ${e.code} ${e.message}`);
      this.toast = '添加失败：只支持白名单图床的 http(s) 地址';
    }
    this.addingPhoto = false;
    setTimeout(() => {
      this.clearToast();
    }, 2000);
  }

  private resetZoom(): void {
    this.zoomOn = false;
    this.zoomFade = 1;
    this.zoomScale = 0.94;
    this.zoomBlur = 18;
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), false);
    this.resetZoom();
    this.pageActive = true;
    this.prefReduceMotion = Store.I.prefString(PREF_REDUCE_MOTION, '0') === '1';
    this.syncWallMotion();
    if (this.livePageWasHidden) {
      this.livePageWasHidden = false;
      if (this.liveTaskSession !== undefined && !Store.I.isSessionCurrent(this.liveTaskSession)) {
        this.resetLiveTaskState();
      } else if (!this.destroyed && !this.loading && this.actorId > 0 && this.canGenerateLivePortrait()) {
        if (this.isLiveTaskActive() || this.liveTaskUserRequested || this.liveTaskState === 'paused') {
          this.queryLivePortraitTask('resume_show');
        }
      }
    }
  }

  onPageHide(): void {
    this.pageActive = false;
    this.livePageWasHidden = true;
    this.stopWallMotion();
    this.stopLivePoll();
    this.livePortraitReadyUrl = '';
  }

  /** 作品按 3 个一组成行，宽度自适应屏幕。 */
  private chunk(list: ActorMediaItem[]): ActorMediaItem[][] {
    const out: ActorMediaItem[][] = [];
    let row: ActorMediaItem[] = [];
    for (let i = 0; i < list.length; i++) {
      row.push(list[i]);
      if (row.length === 3) {
        out.push(row);
        row = [];
      }
    }
    if (row.length > 0) {
      out.push(row);
    }
    return out;
  }

  /** 参演系列：一位演员常在几个系列里反复出现，比一堆散片更好认。
   *  按参演片数倒序；点卡片进系列页，那里还能按系列属性继续收窄。 */
  private async loadSeries(): Promise<void> {
    if (this.actorId <= 0) {
      return;
    }
    try {
      const url: string = Store.I.user + '/api/user/actors/' + this.actorId + '/series?limit=24';
      const text: string = await httpGet(url, Store.I.token);
      const obj = JSON.parse(text) as Record<string, Object>;
      const raw = obj.items;
      const out: ActorSeriesItem[] = [];
      if (Array.isArray(raw)) {
        for (let i = 0; i < raw.length; i++) {
          const it = raw[i] as ActorSeriesItem;
          out.push({ id: Number(it.id), name: String(it.name),
            count: Number(it.count), poster: String(it.poster) });
        }
      }
      this.series = out;
    } catch (err) {
      const e = err as BusinessError;
      console.error('[amane] actor series: ' + e.message);
    }
  }

  @Builder
  SeriesBlock() {
    if (this.series.length > 0) {
      Column({ space: 10 }) {
        Row({ space: 6 }) {
          Text('参演系列')
            .fontSize(15)
            .fontWeight(FontWeight.Bold)
            .fontColor(Theme.TEXT)
          Text(this.series.length.toString())
            .fontSize(9)
            .fontColor(Theme.ON_ACCENT)
            .padding({ left: 5, right: 5, top: 1, bottom: 1 })
            .backgroundColor(Theme.ACCENT)
            .borderRadius(6)
          Blank()
        }
        .width('100%')
        Scroll() {
          Row({ space: 10 }) {
            ForEach(this.series, (s: ActorSeriesItem) => {
              Column({ space: 5 }) {
                Image(Store.I.img(s.poster))
                  .width(96)
                  .aspectRatio(0.704)
                  .objectFit(ImageFit.Cover)
                  .borderRadius(9)
                  .backgroundColor(Theme.CARD)
                Text(s.name)
                  .fontSize(11)
                  .fontColor(Theme.TEXT)
                  .maxLines(2)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                  .width('100%')
                Text(s.count.toString() + ' 部')
                  .fontSize(9)
                  .fontColor(Theme.TEXT_FAINT)
                  .width('100%')
              }
              .width(96)
              .alignItems(HorizontalAlign.Start)
              .onClick(() => {
                const p: SeriesNav = { kind: 'series', id: s.id, name: s.name };
                router.pushUrl({ url: 'ext/facets/FacetPage', params: p }).catch((e: BusinessError) => {
                  console.error('[amane] push facet: ' + e.message);
                });
              })
            }, (s: ActorSeriesItem) => 'as-' + s.id)
          }
        }
        .scrollable(ScrollDirection.Horizontal)
        .scrollBar(BarState.Off)
        .align(Alignment.Start)
        .width('100%')
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)
    }
  }

  private isWorksValid(seq: number, session: AccountSession, append: boolean, offset: number): boolean {
    return !this.destroyed && seq === this.worksRequest && Store.I.isSessionCurrent(session) && (!append || offset === this.works.length);
  }
  private async loadWorks(offset: number, append: boolean): Promise<void> {
    const seq: number = ++this.worksRequest;
    const session: AccountSession = Store.I.captureSession();
    if (!append) { this.loadingMore = false; }
    const url: string = `${Store.I.user}/api/user/actors/${this.actorId}/media` +
      `?offset=${offset}&limit=${WORK_PAGE}&sort_by=release&order=desc`;
    try {
      const text: string = await httpGet(url, Store.I.token);
      if (!this.isWorksValid(seq, session, append, offset)) { return; }
      const r: ActorMediaList = safeActorMediaList(JSON.parse(text) as ActorMediaList);
      this.works = append ? this.works.concat(r.items) : r.items;
      this.total = r.total;
      this.rows = this.chunk(this.works);
    } catch (err) {
      if (!this.isWorksValid(seq, session, append, offset)) { return; }
      const e = err as BusinessError;
      console.error(`[amane] actor works: ${e.code} ${e.message}`);
      if (!append) {
        this.toast = '作品列表加载失败';
      }
    }
    this.loadingMore = false;
  }

  private loadMore(): void {
    if (this.loadingMore || this.loading || this.works.length >= this.total || this.total <= 0) {
      return;
    }
    this.loadingMore = true;
    const offset: number = this.works.length;
    const session: AccountSession = Store.I.captureSession();
    const seq: number = this.worksRequest + 1;
    this.loadWorks(offset, true).catch(() => {
      if (!this.isWorksValid(seq, session, true, offset)) { return; }
      this.loadingMore = false;
    });
  }

  private measures(): string {
    if (this.data.bust <= 0 || this.data.waist <= 0 || this.data.hip <= 0) {
      return '';
    }
    return `${this.data.bust}/${this.data.waist}/${this.data.hip}`;
  }

  onBackPress(): boolean {
    if (this.showAddPhoto) {
      this.showAddPhoto = false;
      this.photoUrl = '';
      return true;
    }
    if (this.activeOutfit !== undefined) {
      this.activeOutfit = undefined;
      return true;
    }
    if (this.showPhotoWall) {
      this.showPhotoWall = false;
      return true;
    }
    return false;
  }

  private photoWallUrls(): string[] {
    if (this.data.avatars.length > 0) {
      return this.data.avatars;
    }
    return this.data.avatar.length > 0 ? [this.data.avatar] : [];
  }

  private contrastColumnPairs(colIdx: number): ContrastPair[] {
    const out: ContrastPair[] = [];
    for (let i = colIdx; i < this.contrastPairs.length; i += 2) {
      out.push(this.contrastPairs[i]);
    }
    return out;
  }

  /** 点「写真 N 张」先打开原比例写真瀑布流（支持双指捏合调列数）；单张时直接全屏看。 */
  private openGallery(): void {
    if (!this.showGallery()) { return; }
    const urls: string[] = this.photoWallUrls();
    if (urls.length === 0) {
      return;
    }
    if (urls.length === 1) {
      this.openGalleryAt(0);
      return;
    }
    this.showPhotoWall = true;
  }

  /** 点瀑布流里任意一张写真，从对应下标全屏浏览。 */
  private openGalleryAt(idx: number): void {
    const urls: string[] = this.photoWallUrls();
    if (urls.length === 0) {
      return;
    }
    const safeIdx: number = Math.max(0, Math.min(idx, urls.length - 1));
    const p: ViewerParams = { urls: urls, index: safeIdx, title: this.data.name };
    router.pushUrl({ url: 'pages/ImageViewerPage', params: p });
  }

  @Builder
  InfoCell(label: string, value: string) {
    Column({ space: 3 }) {
      Text(label)
        .fontSize(10)
        .fontColor(Theme.TEXT_FAINT)
      Text(value.length > 0 ? value : '—')
        .fontSize(13)
        .fontColor(Theme.TEXT)
        .maxLines(1)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
    }
    .alignItems(HorizontalAlign.Start)
    .layoutWeight(1)
  }

  @Builder
  Stills() {
    Column({ space: 10 }) {
      Row({ space: 6 }) {
        Text(!this.contrastFallback ? (this.contrastFlipped ? '里·剧照' : '表·写真') : '盲盒')
          .fontSize(15)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
        if (this.contrastFallback) {
          Text('剧照')
            .fontSize(9)
            .fontColor(Theme.ACCENT)
            .padding({ left: 5, right: 5, top: 1, bottom: 1 })
            .backgroundColor(Theme.ACCENT_SOFT)
            .borderRadius(4)
        }
        Blank()
        if (this.contrastPairs.length > 0) {
          Row({ space: 4 }) {
            SymbolGlyph($r('sys.symbol.arrow_2_circlepath'))
              .fontSize(11)
              .fontColor([this.contrastFlipped ? Theme.ON_ACCENT : Theme.ACCENT_INK])
            Text(this.contrastFlipped ? '回到写真' : '反差一下')
              .fontSize(11)
              .fontWeight(FontWeight.Medium)
              .fontColor(this.contrastFlipped ? Theme.ON_ACCENT : Theme.ACCENT_INK)
          }
          .padding({ left: 10, right: 10, top: 4.5, bottom: 4.5 })
          .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
          .backgroundColor(this.contrastFlipped ? Theme.ACCENT : Theme.accentAlpha(0.20))
          .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
          .borderRadius(11)
          .onClick(() => {
            Haptics.tap();
            animateTo({ duration: 280, curve: Curve.FastOutSlowIn }, () => {
              this.contrastFlipped = !this.contrastFlipped;
            });
          })
        }
        if (this.stillsLoading || this.contrastLoading) {
          Text('加载中…')
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
        } else {
          Text('换一组')
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
            .padding({ left: 10, right: 10, top: 4, bottom: 4 })
            .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
            .backgroundColor('#1FFFFFFF')
            .border({ width: 0.5, color: '#33FFFFFF' })
            .textShadow({ radius: 8, color: '#80000000', offsetX: 0, offsetY: 1 })
            .borderRadius(10)
            .onClick(() => {
              if (!this.contrastFallback) {
                this.loadContrastBox(true);
              } else {
                this.loadStills(true);
              }
            })
        }
      }
      .width('100%')

      if (this.contrastLoading && this.contrastPairs.length === 0) {
        // 光影双面首屏加载态：直接占位 2 列竖版写真骨架，绝不先闪出旧盲盒模块
        Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween }) {
          ForEach([0, 1, 2, 3], (skIdx: number) => {
            Column()
              .width('48.5%')
              .aspectRatio(0.74)
              .borderRadius(12)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.5, color: '#1AFFFFFF' })
              .margin({ bottom: 10 })
          }, (skIdx: number) => `cbsk-${skIdx}`)
        }
        .width('100%')
      } else if (this.contrastPairs.length > 0) {
        if (this.contrastFlipped) {
          // 反差模式自动展开为单列全宽影院剧照流：横版实拍剧照面积扩大 4 倍以上，零裁切、零文字遮挡
          Column({ space: 12 }) {
            ForEach(this.contrastPairs, (pair: ContrastPair, idx: number) => {
              ContrastFlipCard({
                pair: pair,
                globalFlipped: true,
                delayMs: Math.min(idx, 5) * 45,
                liveUrl: this.contrastLiveUrl(pair.id),
                liveActive: this.canPlayStillsLive(),
                onOpenFilm: (mid: number) => {
                  const dp: DetailParams = { id: mid };
                  router.pushUrl({ url: 'pages/DetailPage', params: dp });
                },
                onInvalid: (pairId: string) => {
                  this.removeContrastPair(pairId);
                }
              })
            }, (pair: ContrastPair) => `cbw-${pair.id}`)
          }
          .width('100%')
        } else {
          // 正面写真维持双列独立竖版瀑布流
          Row({ space: 10 }) {
            Column({ space: 10 }) {
              ForEach(this.contrastColumnPairs(0), (pair: ContrastPair, idx: number) => {
                ContrastFlipCard({
                  pair: pair,
                  globalFlipped: false,
                  delayMs: idx * 70,
                  liveUrl: this.contrastLiveUrl(pair.id),
                  liveActive: this.canPlayStillsLive(),
                  onOpenFilm: (mid: number) => {
                    const dp: DetailParams = { id: mid };
                    router.pushUrl({ url: 'pages/DetailPage', params: dp });
                  },
                  onInvalid: (pairId: string) => {
                    this.removeContrastPair(pairId);
                  }
                })
              }, (pair: ContrastPair) => `cbl-${pair.id}`)
            }
            .layoutWeight(1)

            Column({ space: 10 }) {
              ForEach(this.contrastColumnPairs(1), (pair: ContrastPair, idx: number) => {
                ContrastFlipCard({
                  pair: pair,
                  globalFlipped: false,
                  delayMs: idx * 70 + 35,
                  liveUrl: this.contrastLiveUrl(pair.id),
                  liveActive: this.canPlayStillsLive(),
                  onOpenFilm: (mid: number) => {
                    const dp: DetailParams = { id: mid };
                    router.pushUrl({ url: 'pages/DetailPage', params: dp });
                  },
                  onInvalid: (pairId: string) => {
                    this.removeContrastPair(pairId);
                  }
                })
              }, (pair: ContrastPair) => `cbr-${pair.id}`)
            }
            .layoutWeight(1)
          }
          .width('100%')
          .alignItems(VerticalAlign.Top)
        }
      } else if (this.contrastFallback && this.stills.length > 0) {
        // 仅回退模式（老服务端）展示瀑布流
        StillsWall({
          urls: this.stillUrls,
          ratios: this.stillRatios,
          liveUrls: this.stillLiveUrls,
          liveActive: this.canPlayStillsLive(),
          onPick: (i: number) => {
            if (i >= 0 && i < this.stills.length) {
              this.openStill(this.stills[i]);
            }
          },
          onImageError: (_i: number, url: string) => {
            this.removeStill(url);
          }
        })
      }
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }

  @Builder
  WorkCell(m: ActorMediaItem) {
    // 复用媒体库那张卡：这样「破解 / 流出 / 无码 / 中字」和评分都自带，
    // 不必每个页面各画一套（之前这里就是漏掉来源标记的地方）。
    Column() {
      PosterCard({
        item: posterItem(m.id, m.number, m.title, m.release, m.poster, m.score, m.marks,
          m.my_rating === undefined ? 0 : m.my_rating),
        fluid: true,
        showTitle: false,
        onTap: () => {
          const params: DetailParams = { id: m.id };
          router.pushUrl({ url: 'pages/DetailPage', params: params });
        }
      })
    }
    .layoutWeight(1)
  }

  @Builder
  WorkRow(row: ActorMediaItem[]) {
    Row({ space: 9 }) {
      ForEach(row, (m: ActorMediaItem) => {
        this.WorkCell(m)
      }, (m: ActorMediaItem) => `work-${m.id}`)
      if (row.length < 3) {
        Blank()
      }
    }
    .width('100%')
    .alignItems(VerticalAlign.Top)
  }

  @Builder
  Header() {
    Stack({ alignContent: Alignment.BottomStart }) {
      Column() {
        Text(this.actorInitial())
          .fontSize(64)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT_FAINT)
      }
      .width('100%')
      .height(360)
      .padding({ bottom: 96 })
      .backgroundColor(Theme.CARD_HI)
      .justifyContent(FlexAlign.Center)
      .alignItems(HorizontalAlign.Center)
      // Keep the branches bound to @State. Each entry captures its own URL
      // so a late image callback cannot hide or expose a newer portrait.
      if (this.data.avatar.length > 0 && this.avatarBrokenUrl !== this.data.avatar) {
        ForEach([this.data.avatar], (avatar: string) => {
          Image(Store.I.img(avatar))
            .width('100%')
            .height(360)
            .objectFit(ImageFit.Cover)
            .onError(() => {
              if (!this.destroyed && avatar === this.data.avatar) {
                this.avatarBrokenUrl = avatar;
              }
            })
        }, (avatar: string) => avatar)
      }
      if (this.shouldShowLivePortrait()) {
        ForEach([this.livePortraitUrl()], (live: string) => {
          Image(Store.I.imgPlain(live))
            .key(`live-portrait-${live}`)
            .width('100%')
            .height(360)
            .objectFit(ImageFit.Cover)
            .opacity(this.livePortraitReadyUrl === live ? 1 : 0)
            .onComplete(() => {
              if (!this.destroyed && this.shouldShowLivePortrait() && live === this.livePortraitUrl()) {
                this.livePortraitReadyUrl = live;
              }
            })
            .onError(() => {
              if (!this.destroyed && this.shouldShowLivePortrait() && live === this.livePortraitUrl()) {
                this.livePortraitReadyUrl = '';
                this.livePortraitBrokenUrl = live;
                this.showTimedToast('动态肖像暂时未能加载，已保留静态画面。');
              }
            })
        }, (live: string) => live)
      }
      Column()
        .width('100%')
        .height(360)
        .linearGradient({
          angle: 180,
          colors: [['#00000000', 0.35], ['#990B0B0F', 0.82], ['#0B0B0F', 1.0]]
        })
        .hitTestBehavior(HitTestMode.None)
      Column({ space: 7 }) {
        // 一小段强调色：这块面板是「压在照片上的一张卡」，给它一个视觉起点，
        // 不然彩色大图下面半透明黑块会显得脏。
        Row() {
        }
        .width(26)
        .height(3)
        .borderRadius(2)
        .backgroundColor(Theme.ACCENT)
        .margin({ bottom: 1 })
        Text(this.data.name.length > 0 ? this.data.name : this.pendingName)
          .fontSize(24)
          .fontWeight(FontWeight.Bold)
          .letterSpacing(0.6)
          .fontColor('#FFFFFF')
          .maxLines(2)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
        if (this.data.tagline.length > 0) {
          Text(this.data.tagline)
            .fontSize(11)
            .letterSpacing(0.2)
            .fontColor('#C9C9D8')
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }
        // 三个数字做成小胶囊：以前是三行灰字，挤在一起分不清哪行是重点
        Flex({ wrap: FlexWrap.Wrap }) {
          Text(`${this.data.count} 部作品`)
            .fontSize(10)
            .fontColor('#EDEDF5')
            .padding({ left: 9, right: 9, top: 4, bottom: 4 })
            .backgroundColor('#26FFFFFF')
            .borderRadius(10)
            .margin({ right: 6, top: 2 })
          if (this.data.gender === 'female') {
            Text('女优')
              .fontSize(10)
              .fontColor('#EDEDF5')
              .padding({ left: 9, right: 9, top: 4, bottom: 4 })
              .backgroundColor('#26FFFFFF')
              .borderRadius(10)
              .margin({ right: 6, top: 2 })
          }
          if (this.showGallery() && this.data.avatars.length > 0) {
            Text(`${this.data.avatars.length} 张写真`)
              .fontSize(10)
              .fontColor('#EDEDF5')
              .padding({ left: 9, right: 9, top: 4, bottom: 4 })
              .backgroundColor('#26FFFFFF')
              .borderRadius(10)
              .margin({ right: 6, top: 2 })
          }
          Text(this.radarFollow
            ? (this.radarTotal > 0 ? `追更中 ${this.radarOwned}/${this.radarTotal}` : '追更雷达 ✓')
            : '+ 追更雷达')
            .fontSize(10)
            .fontWeight(FontWeight.Medium)
            .fontColor(this.radarFollow ? Theme.ON_ACCENT : Theme.ACCENT_INK)
            .padding({ left: 9, right: 9, top: 4, bottom: 4 })
            .backgroundColor(this.radarFollow ? Theme.ACCENT : Theme.accentAlpha(0.22))
            .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
            .borderRadius(10)
            .margin({ right: 6, top: 2 })
            .onClick(() => {
              this.toggleRadar();
            })
          if (Store.I.me !== undefined && Store.I.isAdmin()) {
            Text('转存本地')
              .fontSize(10)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .padding({ left: 9, right: 9, top: 4, bottom: 4 })
              .backgroundColor(Theme.accentAlpha(0.18))
              .border({ width: 0.6, color: Theme.inkAlpha(0.42) })
              .borderRadius(10)
              .margin({ right: 6, top: 2 })
              .onClick(() => {
                this.showActorLocalCopy = true;
              })
          }
          if (this.hasLivePortraitEntry()) {
            Text(this.livePortraitChipLabel())
              .fontSize(10)
              .fontWeight(FontWeight.Medium)
              .fontColor(this.shouldShowLivePortrait() ? Theme.ON_ACCENT : Theme.ACCENT_INK)
              .padding({ left: 9, right: 9, top: 4, bottom: 4 })
              .backgroundColor(this.shouldShowLivePortrait() ? Theme.ACCENT : Theme.accentAlpha(0.22))
              .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
              .borderRadius(10)
              .margin({ top: 2 })
              .onClick(() => {
                this.openLivePortraitSheet();
              })
          }
        }
        .width('100%')
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)
      .padding({ left: 15, right: 15, top: 13, bottom: 14 })
      .margin({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 16 })
      .borderRadius(18)
      .backgroundColor('#B3101018')
      .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
      .border({ width: 0.5, color: '#33FFFFFF' })
      .shadow({ radius: 18, color: '#66000000', offsetY: 6 })
      .hitTestBehavior(HitTestMode.Transparent)
    }
    .width('100%')
    .height(360)
    .onVisibleAreaChange([0.0, 0.15], (_isExpanding: boolean, currentRatio: number) => {
      const vis: boolean = currentRatio >= 0.15;
      if (this.heroVisible !== vis) {
        this.heroVisible = vis;
        if (!vis) {
          this.livePortraitReadyUrl = '';
        }
      }
    })
    .onClick(() => {
      this.openGallery();
    })
  }

  @Builder
  LivePortraitTaskBar() {
    Column() {
      Column({ space: 8 }) {
        Row({ space: 8 }) {
          Text(this.liveTaskBadgeLabel())
            .fontSize(10)
            .fontWeight(FontWeight.Medium)
            .fontColor(this.isLiveTaskActive() ? Theme.ON_ACCENT : Theme.ACCENT_INK)
            .padding({ left: 8, right: 8, top: 3, bottom: 3 })
            .backgroundColor(this.isLiveTaskActive() ? Theme.ACCENT : Theme.accentAlpha(0.20))
            .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
            .borderRadius(9)
          Text('动态肖像')
            .fontSize(12)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
          if ((this.isLiveTaskActive() && this.liveTaskNotice.length === 0) ||
            this.liveTaskBusy || this.liveTaskChecking) {
            LoadingProgress()
              .width(14)
              .height(14)
              .color(Theme.ACCENT)
          }
          Blank()
        }
        .width('100%')

        if (this.liveTaskDisplayMessage().length > 0) {
          Text(this.liveTaskDisplayMessage())
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .lineHeight(17)
            .width('100%')
        }

        if (this.liveTaskNotice.length > 0 && this.liveTaskNotice !== this.liveTaskDisplayMessage()) {
          Text(this.liveTaskNotice)
            .fontSize(11)
            .fontColor(Theme.ACCENT_INK)
            .lineHeight(16)
            .width('100%')
        }

        Flex({ wrap: FlexWrap.Wrap }) {
          if (this.canPauseLiveTask()) {
            Text('暂停')
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
              .padding({ left: 10, right: 10, top: 4.5, bottom: 4.5 })
              .backgroundColor(Theme.CARD_HI)
              .border({ width: 0.5, color: Theme.STROKE_HI })
              .borderRadius(11)
              .opacity(this.liveTaskBusy ? 0.55 : 1)
              .margin({ right: 6, top: 2 })
              .onClick(() => {
                if (!this.liveTaskBusy) {
                  this.controlLivePortraitTask('pause');
                }
              })
          }
          if (this.canResumeLiveTask()) {
            Text('继续')
              .fontSize(11)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .padding({ left: 10, right: 10, top: 4.5, bottom: 4.5 })
              .backgroundColor(Theme.accentAlpha(0.22))
              .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
              .borderRadius(11)
              .opacity(this.liveTaskBusy ? 0.55 : 1)
              .margin({ right: 6, top: 2 })
              .onClick(() => {
                if (!this.liveTaskBusy) {
                  this.controlLivePortraitTask('resume');
                }
              })
          }
          if (this.canStopLiveTask()) {
            Text('停止')
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
              .padding({ left: 10, right: 10, top: 4.5, bottom: 4.5 })
              .backgroundColor(Theme.CARD_HI)
              .border({ width: 0.5, color: Theme.STROKE_HI })
              .borderRadius(11)
              .opacity(this.liveTaskBusy ? 0.55 : 1)
              .margin({ right: 6, top: 2 })
              .onClick(() => {
                if (!this.liveTaskBusy) {
                  this.controlLivePortraitTask('stop');
                }
              })
          }
          if (this.canRetryLiveTask()) {
            Text('重试')
              .fontSize(11)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .padding({ left: 10, right: 10, top: 4.5, bottom: 4.5 })
              .backgroundColor(Theme.accentAlpha(0.22))
              .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
              .borderRadius(11)
              .opacity(this.liveTaskBusy ? 0.55 : 1)
              .margin({ right: 6, top: 2 })
              .onClick(() => {
                if (!this.liveTaskBusy) {
                  this.startLivePortraitTask(this.livePortraitUrl().length > 0);
                }
              })
          }
          if (this.liveTaskState === 'ready' && this.liveTaskCompletedInSession && this.liveTaskNotice.length === 0) {
            Text('换一帧')
              .fontSize(11)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .padding({ left: 10, right: 10, top: 4.5, bottom: 4.5 })
              .backgroundColor(Theme.accentAlpha(0.22))
              .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
              .borderRadius(11)
              .opacity(this.liveTaskBusy ? 0.55 : 1)
              .margin({ right: 6, top: 2 })
              .onClick(() => {
                if (!this.liveTaskBusy) {
                  this.startLivePortraitTask(true);
                }
              })
          }
          if (this.liveTaskNotice.length > 0) {
            Text('刷新进度')
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
              .padding({ left: 10, right: 10, top: 4.5, bottom: 4.5 })
              .backgroundColor(Theme.CARD_HI)
              .border({ width: 0.5, color: Theme.STROKE_HI })
              .borderRadius(11)
              .opacity(this.liveTaskBusy || this.liveTaskChecking ? 0.55 : 1)
              .margin({ right: 6, top: 2 })
              .onClick(() => {
                if (!this.liveTaskBusy && !this.liveTaskChecking) {
                  this.queryLivePortraitTask('manual');
                }
              })
          }
        }
        .width('100%')
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)
      .padding({ left: 12, right: 12, top: 10, bottom: 10 })
      .backgroundColor(Theme.CARD)
      .borderRadius(Theme.RADIUS)
      .border({ width: 0.5, color: Theme.STROKE })
    }
    .width('100%')
    .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 10 })
  }

  /**
   * 头部下方的操作条。
   * 之前把「＋」放在图片右上角，实际被图片和渐变盖住、点不到；
   * 写真入口也只是一行灰字，藏在玻璃面板里。现在做成两条明确的按钮。
   */
  @Builder
  ActorActions() {
    Row({ space: 10 }) {
      Row({ space: 6 }) {
        Text('🖼')
          .fontSize(13)
        Text(this.data.avatars.length > 0 ? `写真 ${this.data.avatars.length} 张` : '写真库')
          .fontSize(13)
          .fontColor(Theme.TEXT)
      }
      .layoutWeight(1)
      .height(40)
      .justifyContent(FlexAlign.Center)
      .backgroundColor(Theme.CARD)
      .borderRadius(20)
      .border({ width: 0.5, color: '#26FFFFFF' })
      .onClick(() => {
        if (this.data.avatars.length > 0) {
          this.openGallery();
        } else {
          this.showAddPhoto = true;
        }
      })

      Row({ space: 6 }) {
        Text('＋')
          .fontSize(15)
          .fontColor(Theme.ON_ACCENT)
        Text('加写真')
          .fontSize(13)
          .fontColor(Theme.ON_ACCENT)
      }
      .layoutWeight(1)
      .height(40)
      .justifyContent(FlexAlign.Center)
      .backgroundColor(Theme.ACCENT)
      .borderRadius(20)
      .onClick(() => {
        this.showAddPhoto = true;
      })
    }
    .width('100%')
    .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 12 })
  }

  @Builder
  Profile() {
    Column({ space: 12 }) {
      Row({ space: 10 }) {
        this.InfoCell('生日', this.data.birthday)
        this.InfoCell('身高', this.data.height > 0 ? `${this.data.height} cm` : '')
        this.InfoCell('罩杯', this.data.cup)
      }
      .width('100%')
      Row({ space: 10 }) {
        this.InfoCell('三围 B/W/H', this.measures())
        this.InfoCell('出生地', this.data.birthplace)
        this.RateRow()
        this.InfoCell('资料更新', this.data.updated_at.length >= 10 ? this.data.updated_at.substring(0, 10) : '')
      }
      .width('100%')
      if (this.data.aliases.length > 0) {
        Column({ space: 7 }) {
          Text('别名')
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
            .width('100%')
          Flex({ wrap: FlexWrap.Wrap }) {
            ForEach(this.data.aliases, (alias: string) => {
              Text(alias)
                .fontSize(11)
                .fontColor(Theme.TEXT_DIM)
                .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
                .backgroundColor('#1FFFFFFF')
                .border({ width: 0.5, color: '#33FFFFFF' })
                .textShadow({ radius: 8, color: '#80000000', offsetX: 0, offsetY: 1 })
                .borderRadius(11)
                .margin({ right: 6, bottom: 6 })
            }, (alias: string) => `alias-${alias}`)
          }
          .width('100%')
        }
        .alignItems(HorizontalAlign.Start)
        .width('100%')
      }
    }
    .width('100%')
    .padding(14)
    .backgroundColor(Theme.CARD)
    .borderRadius(Theme.RADIUS)
  }

  @Builder
  Overview() {
    Column({ space: 8 }) {
      Text('简介')
        .fontSize(12)
        .fontColor(Theme.TEXT_FAINT)
        .width('100%')
      Text(this.data.overview)
        .fontSize(13)
        .fontColor(Theme.TEXT_DIM)
        .lineHeight(22)
        .maxLines(this.expanded ? 80 : 5)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .width('100%')
      Text(this.expanded ? '收起' : '展开全文')
        .fontSize(11)
        .fontColor(Theme.ACCENT)
        .onClick(() => {
          this.expanded = !this.expanded;
        })
    }
    .alignItems(HorizontalAlign.Start)
    .width('100%')
  }

  /** 统一转场（2.6.1.18）：二级页统一 200ms 淡入，不再硬切。 */
  pageTransition(): void {
    PageTransitionEnter({ type: RouteType.None, duration: 200, curve: Curve.EaseOut })
      .opacity(0)
    PageTransitionExit({ type: RouteType.None, duration: 160, curve: Curve.EaseIn })
      .opacity(0)
  }

  build() {
    Stack({ alignContent: Alignment.TopStart }) {
      if (this.loading) {
        Column() {
          LoadingProgress()
            .width(30)
            .height(30)
            .color(Theme.ACCENT)
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.Center)
      } else if (this.error.length > 0) {
        Column({ space: 12 }) {
          Text('☺')
            .fontSize(36)
            .fontColor(Theme.TEXT_FAINT)
          Text(this.error)
            .fontSize(13)
            .fontColor(Theme.TEXT_DIM)
            .onClick(() => {
              this.error = '';
              this.loading = true;
              this.load();
            })
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.Center)
      } else {
        List({ space: 0 }) {
          ListItem() {
            Column() {
              this.Header()
              if (this.shouldShowLiveTaskBar()) {
                this.LivePortraitTaskBar()
              }
              if (this.showGallery()) {
                this.ActorActions()
              }
            }
            .width('100%')
          }
          ListItem() {
            Column({ space: 18 }) {
              this.Profile()
              if (this.data.overview.length > 0) {
                this.Overview()
              }
              // Phase 5c：官方 SNS 快捷跳转胶囊（零爬虫，直接跳转核验页/官方站）
              if (this.snsLinks.length > 0) {
                Scroll() {
                  Row({ space: 8 }) {
                    ForEach(this.snsLinks, (lk: ActorSnsLink) => {
                      Text(lk.handle.length > 0 ? `↗ ${lk.handle}` : `↗ ${lk.platform}`)
                        .fontSize(11)
                        .fontColor(lk.verified === 1 ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                        .padding({ left: 11, right: 11, top: 5, bottom: 5 })
                        .backgroundColor(lk.verified === 1 ? Theme.accentAlpha(0.16) : '#16FFFFFF')
                        .border({ width: 0.6, color: lk.verified === 1 ? Theme.inkAlpha(0.38) : '#20FFFFFF' })
                        .borderRadius(12)
                        .onClick(() => {
                          const wp: WebNavParams = { url: lk.url, title: `${this.data.name} · ${lk.handle}` };
                          router.pushUrl({ url: 'pages/WebPage', params: wp });
                        })
                    }, (lk: ActorSnsLink) => `sns-${lk.platform}-${lk.url}`)
                  }
                }
                .scrollable(ScrollDirection.Horizontal)
                .scrollBar(BarState.Off)
                .width('100%')
              }
              // Phase 4：三维度人设衣橱（穿搭 / 外观 / 状态切换）
              if (this.showGallery() && this.hasAnyWardrobe()) {
                Column({ space: 8 }) {
                  Row({ space: 8 }) {
                    Text('人设衣橱')
                      .fontSize(15)
                      .fontWeight(FontWeight.Bold)
                      .fontColor(Theme.TEXT)
                    Blank()
                    Row({ space: 4 }) {
                      if (this.wardrobeOutfit.length > 0) {
                        Text(`穿搭 ${this.wardrobeOutfit.length}`)
                          .fontSize(11)
                          .fontWeight(this.wardrobeDim === 'outfit' ? FontWeight.Bold : FontWeight.Normal)
                          .fontColor(this.wardrobeDim === 'outfit' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                          .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                          .backgroundColor(this.wardrobeDim === 'outfit' ? Theme.ACCENT : Theme.CARD)
                          .borderRadius(12)
                          .onClick(() => { this.wardrobeDim = 'outfit'; })
                      }
                      if (this.wardrobeLook.length > 0) {
                        Text(`外观 ${this.wardrobeLook.length}`)
                          .fontSize(11)
                          .fontWeight(this.wardrobeDim === 'look' ? FontWeight.Bold : FontWeight.Normal)
                          .fontColor(this.wardrobeDim === 'look' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                          .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                          .backgroundColor(this.wardrobeDim === 'look' ? Theme.ACCENT : Theme.CARD)
                          .borderRadius(12)
                          .onClick(() => { this.wardrobeDim = 'look'; })
                      }
                      if (this.wardrobeState.length > 0) {
                        Text(`状态 ${this.wardrobeState.length}`)
                          .fontSize(11)
                          .fontWeight(this.wardrobeDim === 'state' ? FontWeight.Bold : FontWeight.Normal)
                          .fontColor(this.wardrobeDim === 'state' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                          .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                          .backgroundColor(this.wardrobeDim === 'state' ? Theme.ACCENT : Theme.CARD)
                          .borderRadius(12)
                          .onClick(() => { this.wardrobeDim = 'state'; })
                      }
                    }
                  }
                  .width('100%')
                  .alignItems(VerticalAlign.Center)

                  Scroll() {
                    Row({ space: 10 }) {
                      ForEach(this.activeWardrobeList(), (o: WardrobeOutfit) => {
                        Stack({ alignContent: Alignment.BottomStart }) {
                          Image(Store.I.img(o.cover))
                            .width(100)
                            .height(146)
                            .objectFit(ImageFit.Cover)
                            .borderRadius(12)
                            .backgroundColor(Theme.CARD)
                          Column()
                            .width(100)
                            .height(58)
                            .borderRadius({ bottomLeft: 12, bottomRight: 12 })
                            .linearGradient({
                              angle: 180,
                              colors: [['#00000000', 0.0], ['#D90B0B0F', 1.0]]
                            })
                          Column({ space: 2 }) {
                            Text(o.name)
                              .fontSize(12)
                              .fontWeight(FontWeight.Bold)
                              .fontColor('#FFFFFF')
                              .maxLines(1)
                            Text(o.film_count > 0 ? `${o.film_count} 部 · ${o.count} 张` : `${o.count} 张`)
                              .fontSize(9.5)
                              .fontColor(Theme.ACCENT_INK)
                          }
                          .padding({ left: 8, right: 8, bottom: 8 })
                          .alignItems(HorizontalAlign.Start)
                        }
                        .width(100)
                        .height(146)
                        .border({ width: 0.6, color: '#26FFFFFF' })
                        .borderRadius(12)
                        .onClick(() => {
                          this.outfitViewMode = 'stills';
                          this.activeOutfit = o;
                          this.loadWardrobePeers(o);
                        })
                      }, (o: WardrobeOutfit) => `wd-${this.wardrobeDim}-${o.name}-${o.count}`)
                    }
                  }
                  .scrollable(ScrollDirection.Horizontal)
                  .scrollBar(BarState.Off)
                  .width('100%')
                }
                .width('100%')
                .alignItems(HorizontalAlign.Start)
              }
              if (this.contrastLoading || this.contrastPairs.length > 0 || (this.contrastFallback && this.stills.length > 0)) {
                Column() {
                  this.Stills()
                }
                .width('100%')
                .margin({ top: 18, bottom: 18 })
                .onVisibleAreaChange([0.0, 0.01], (_growing: boolean, ratio: number) => {
                  this.wallVisible = ratio >= 0.01;
                  this.syncWallMotion();
                })
              }

              // 参演系列：独立于剧照（没剧照也要显示），点了进系列页
              if (this.series.length > 0) {
                Column() {
                  this.SeriesBlock()
                }
                .width('100%')
                .margin({ top: 18, bottom: 18 })
              }

              Row({ space: 8 }) {
                Text(`作品 · ${this.total}`)
                  .fontSize(14)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                Blank()
                if (AppConfig.ENABLE_INGEST) {
                  ActorIngestButton({ actorId: this.actorId, actorName: this.data.name })
                }
                Text('共演')
                  .fontSize(11)
                  .fontColor(Theme.TEXT_DIM)
                  .padding({ left: 11, right: 11, top: 5, bottom: 5 })
                  .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
                  .backgroundColor('#1FFFFFFF')
                  .border({ width: 0.5, color: '#33FFFFFF' })
                  .textShadow({ radius: 8, color: '#80000000', offsetX: 0, offsetY: 1 })
                  .borderRadius(11)
                  .onClick(() => {
                    router.pushUrl({ url: 'ext/actors/CastFinderPage' });
                  })
                Text('筛选 ›')
                  .fontSize(11)
                  .fontColor(Theme.ACCENT_INK)
                  .padding({ left: 11, right: 11, top: 5, bottom: 5 })
                  .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
                  .backgroundColor(Theme.accentAlpha(0.22))
                  .border({ width: 0.75, color: Theme.inkAlpha(0.50) })
                  .borderRadius(11)
                  .onClick(() => {
                    const p: ActorParams = { id: this.actorId, name: this.data.name };
                    router.pushUrl({ url: 'ext/actors/ActorWorksPage', params: p });
                  })
              }
              .width('100%')
            }
            .width('100%')
            .alignItems(HorizontalAlign.Start)
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 14 })
          }

          ForEach(this.rows, (row: ActorMediaItem[]) => {
            ListItem() {
              this.WorkRow(row)
            }
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 10 })
          }, (row: ActorMediaItem[]) => `wrow-${row[0].id}`)

          ListItem() {
            Column() {
              if (this.works.length < this.total) {
                Text(this.loadingMore ? '加载中…' : '加载更多作品')
                  .fontSize(12)
                  .fontColor(Theme.ACCENT)
                  .padding({ left: 16, right: 16, top: 9, bottom: 9 })
                  .backgroundColor(Theme.ACCENT_SOFT)
                  .borderRadius(14)
                  .onClick(() => {
                    this.loadMore();
                  })
              } else if (this.works.length === 0) {
                Text('暂无作品')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_FAINT)
              } else {
                Text('— 已经到底了 —')
                  .fontSize(10)
                  .fontColor(Theme.TEXT_FAINT)
              }
            }
            .width('100%')
            .padding({ top: 6, bottom: 28 })
          }
        }
        .width('100%')
        .height('100%')
        .scrollBar(BarState.Off)
        .edgeEffect(EdgeEffect.Spring)
        .onReachEnd(() => {
          this.loadMore();
        })
        .padding({ bottom: 0 })
      }

      // 顶栏：返回 + 收藏（七十二改：换成与全站同一颗返回球 / 同一个字形方块）。
      // 这两颗压在大图上，走 `scrim`（多垫一层 25% 黑），不然亮海报上箭头会糊掉。
      Row({ space: 8 }) {
        GlassBack({
          scrim: true,
          onTap: () => {
            router.back();
          }
        })

        Blank()

        GlassGlyph({
          glyph: this.fav ? '♥' : '♡',
          active: this.fav,
          glyphSize: 15,
          onTap: () => {
            this.toggleFav();
          }
        })
      }
      .width('100%')
      .padding({ left: 12, right: 12, top: 8 })

      if (this.zoomOn) {
        Stack() {
          Image(Store.I.img(this.zoomUrl))
            .width('100%')
            .height('100%')
            .objectFit(ImageFit.Cover)
            .blur(40)
            .opacity(0.5)
          Image(Store.I.img(this.zoomUrl))
            .width('100%')
            .height('100%')
            .objectFit(ImageFit.Contain)
            .blur(this.zoomBlur)
        }
        .width('100%')
        .height('100%')
        .backgroundColor('#000000')
        .scale({ x: this.zoomScale, y: this.zoomScale })
        .opacity(this.zoomFade)
      }

      if (this.showPhotoWall) {
        Column() {
          Row({ space: 10 }) {
            GlassBack({
              onTap: () => {
                this.showPhotoWall = false;
              }
            })
            Column({ space: 1 }) {
              Text(`${this.data.name} · 写真`)
                .fontSize(15)
                .fontWeight(FontWeight.Bold)
                .fontColor(Theme.TEXT)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
              Text(`共 ${this.photoWallUrls().length} 张 · 双指捏合调列数 · 点图全屏`)
                .fontSize(10.5)
                .fontColor(Theme.TEXT_FAINT)
            }
            .layoutWeight(1)
            .alignItems(HorizontalAlign.Start)

            Text('+ 加写真')
              .fontSize(11.5)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
              .backgroundColor(Theme.accentAlpha(0.20))
              .border({ width: 0.6, color: Theme.inkAlpha(0.45) })
              .borderRadius(12)
              .onClick(() => {
                this.showAddPhoto = true;
              })
          }
          .width('100%')
          .padding({ left: 12, right: 12, top: 8, bottom: 10 })

          Scroll() {
            Column() {
              StillsWall({
                urls: this.photoWallUrls(),
                ratios: [],
                onPick: (i: number) => {
                  this.openGalleryAt(i);
                }
              })
            }
            .width('100%')
            .padding({ left: 12, right: 12, bottom: 28 })
          }
          .layoutWeight(1)
          .width('100%')
          .scrollBar(BarState.Off)
        }
        .width('100%')
        .height('100%')
        .backgroundColor(Theme.BG)
      }

      if (this.showAddPhoto) {
        Column() {
          Column({ space: 12 }) {
            Text('写真库')
              .fontSize(15)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
              .width('100%')
            Text('现在已经 ' + `${this.data.avatars.length}` + ' 张。可以从相册传一张，或者按名字自动去图库找。')
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
              .width('100%')

            // 主入口：相册上传
            Row({ space: 8 }) {
              Text('＋')
                .fontSize(15)
                .fontColor(Theme.ON_ACCENT)
              Text(this.addingPhoto ? '上传中…' : '从相册上传')
                .fontSize(13)
                .fontColor(Theme.ON_ACCENT)
            }
            .width('100%')
            .height(42)
            .justifyContent(FlexAlign.Center)
            .backgroundColor(Theme.ACCENT)
            .borderRadius(10)
            .onClick(() => {
              this.pickPhoto();
            })

            Row({ space: 8 }) {
              Text('⟳')
                .fontSize(14)
                .fontColor(Theme.ACCENT)
              Text(this.fetchingPhoto ? '正在找图…' : '自动补图（gfriends）')
                .fontSize(13)
                .fontColor(Theme.TEXT)
            }
            .width('100%')
            .height(42)
            .justifyContent(FlexAlign.Center)
            .backgroundColor(Theme.CARD_HI)
            .borderRadius(10)
            .border({ width: 0.5, color: '#26FFFFFF' })
            .onClick(() => {
              this.fetchPhotos();
            })

            Text('或者粘图片直链（只收白名单图床）')
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
              .width('100%')
              .margin({ top: 2 })

            TextInput({ placeholder: 'https://...jpg', text: this.photoUrl })
              .height(38)
              .fontSize(12)
              .fontColor(Theme.TEXT)
              .placeholderColor(Theme.TEXT_FAINT)
              .placeholderFont({ size: 11 })
              .backgroundColor(Theme.CARD_HI)
              .borderRadius(8)
              .padding({ left: 10, right: 10 })
              .width('100%')
              .onChange((v: string) => {
                this.photoUrl = v;
              })

            Row({ space: 10 }) {
              Blank()
              Text('关闭')
                .fontSize(12)
                .fontColor(Theme.TEXT_DIM)
                .padding({ left: 14, right: 14, top: 7, bottom: 7 })
                .onClick(() => {
                  this.showAddPhoto = false;
                  this.photoUrl = '';
                })
              Text(this.addingPhoto ? '保存中…' : '保存直链')
                .fontSize(12)
                .fontColor(Theme.ACCENT_INK)
                .padding({ left: 18, right: 18, top: 7, bottom: 7 })
                .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
                .backgroundColor(Theme.accentAlpha(0.22))
                .border({ width: 0.75, color: Theme.inkAlpha(0.50) })
                .borderRadius(16)
                .onClick(() => {
                  this.addPhoto();
                })
            }
            .width('100%')
          }
          .width('88%')
          .padding(16)
          .backgroundColor(Theme.BG_RAISED)
          .borderRadius(16)
          .border({ width: 0.5, color: '#26FFFFFF' })
          .onClick(() => {
            // 吞掉点击，避免穿到遮罩
          })
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.Center)
        .backgroundColor('#99000000')
        .onClick(() => {
          this.showAddPhoto = false;
        })
      }

      // Phase 4：人设衣橱沉浸相册弹层（支持顶部切换「看剧照 | 看对应作品」）
      if (this.activeOutfit !== undefined) {
        Column() {
          Column({ space: 12 }) {
            Row({ space: 8 }) {
              Text(`${this.data.name} · ${this.activeOutfit.name}`)
                .fontSize(15)
                .fontWeight(FontWeight.Bold)
                .fontColor('#FFFFFF')
                .layoutWeight(1)
                .maxLines(1)
              Row({ space: 4 }) {
                Text('剧照')
                  .fontSize(11)
                  .fontColor(this.outfitViewMode === 'stills' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                  .backgroundColor(this.outfitViewMode === 'stills' ? Theme.ACCENT : '#22FFFFFF')
                  .borderRadius(11)
                  .onClick(() => { this.outfitViewMode = 'stills'; })
                Text('对应作品')
                  .fontSize(11)
                  .fontColor(this.outfitViewMode === 'films' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                  .backgroundColor(this.outfitViewMode === 'films' ? Theme.ACCENT : '#22FFFFFF')
                  .borderRadius(11)
                  .onClick(() => { this.outfitViewMode = 'films'; })
              }
              SymbolGlyph($r('sys.symbol.xmark'))
                .fontSize(14)
                .fontColor(['#B3FFFFFF'])
                .padding(4)
                .onClick(() => { this.activeOutfit = undefined; })
            }
            .width('100%')

            Scroll() {
              if (this.outfitViewMode === 'stills') {
                Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween }) {
                  ForEach(this.activeOutfit.stills, (st: WardrobeStill) => {
                    Column({ space: 4 }) {
                      Image(Store.I.img(st.portrait_url !== undefined && st.portrait_url.length > 0 ? st.portrait_url : st.url))
                        .width('100%')
                        .aspectRatio(0.67)
                        .objectFit(ImageFit.Cover)
                        .borderRadius(10)
                        .backgroundColor(Theme.CARD)
                      Text(st.number)
                        .fontSize(10)
                        .fontColor(Theme.ACCENT_INK)
                    }
                    .width('48.5%')
                    .margin({ bottom: 10 })
                    .alignItems(HorizontalAlign.Start)
                    .onClick(() => {
                      if (st.metadata_id > 0) {
                        this.activeOutfit = undefined;
                        const dp: DetailParams = { id: st.metadata_id };
                        router.pushUrl({ url: 'pages/DetailPage', params: dp });
                      }
                    })
                  }, (st: WardrobeStill) => `wds-${st.still_key}`)
                }
                .width('100%')
              } else {
                Column({ space: 8 }) {
                  ForEach(this.outfitUniqueFilms(this.activeOutfit), (st: WardrobeStill) => {
                    Row({ space: 10 }) {
                      Image(Store.I.img(st.url))
                        .width(86)
                        .height(54)
                        .objectFit(ImageFit.Cover)
                        .borderRadius(8)
                      Column({ space: 3 }) {
                        Text(st.number)
                          .fontSize(12)
                          .fontWeight(FontWeight.Bold)
                          .fontColor(Theme.ACCENT_INK)
                        Text(st.title)
                          .fontSize(11.5)
                          .fontColor(Theme.TEXT)
                          .maxLines(2)
                          .textOverflow({ overflow: TextOverflow.Ellipsis })
                      }
                      .alignItems(HorizontalAlign.Start)
                      .layoutWeight(1)
                    }
                    .width('100%')
                    .padding(8)
                    .backgroundColor(Theme.CARD)
                    .borderRadius(10)
                    .onClick(() => {
                      this.activeOutfit = undefined;
                      const dp: DetailParams = { id: st.metadata_id };
                      router.pushUrl({ url: 'pages/DetailPage', params: dp });
                    })
                  }, (st: WardrobeStill) => `wdf-${st.metadata_id}`)
                }
                .width('100%')
              }
            }
            .constraintSize({ maxHeight: 340 })
            .scrollBar(BarState.Off)

            // 还有谁也这么穿 / 也有这造型 同款联想
            if (this.wardrobePeers.length > 0) {
              Column({ space: 8 }) {
                Row() {
                  Text(this.wardrobeDim === 'outfit' ? '还有谁也这么穿' : '还有谁也有这造型')
                    .fontSize(12.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT)
                  Blank()
                  Text('造型墙 ›')
                    .fontSize(11)
                    .fontColor(Theme.ACCENT_INK)
                    .onClick(() => {
                      const o = this.activeOutfit;
                      this.activeOutfit = undefined;
                      router.pushUrl({
                        url: 'pages/VisualChannelsPage',
                        params: {
                          termId: o !== undefined && o.term !== undefined ? o.term : '',
                          termName: o !== undefined ? o.name : ''
                        }
                      });
                    })
                }
                .width('100%')

                Scroll() {
                  Row({ space: 10 }) {
                    ForEach(this.wardrobePeers, (p: WardrobePeer) => {
                      Column({ space: 4 }) {
                        Image(Store.I.img(p.cover !== undefined && p.cover.length > 0 ? p.cover : (p.avatar || '')))
                          .width(54)
                          .height(54)
                          .objectFit(ImageFit.Cover)
                          .borderRadius(27)
                          .backgroundColor(Theme.CARD)
                        Text(p.name)
                          .fontSize(10.5)
                          .fontColor(Theme.TEXT)
                          .maxLines(1)
                          .textOverflow({ overflow: TextOverflow.Ellipsis })
                          .width(58)
                          .textAlign(TextAlign.Center)
                      }
                      .onClick(() => {
                        this.activeOutfit = undefined;
                        const ap: ActorParams = { id: p.actor_id, name: p.name };
                        router.pushUrl({ url: 'ext/actors/ActorDetailPage', params: ap });
                      })
                    }, (p: WardrobePeer) => `wp-${p.actor_id}`)
                  }
                }
                .scrollable(ScrollDirection.Horizontal)
                .scrollBar(BarState.Off)
                .width('100%')
                .height(78)
              }
              .width('100%')
              .padding({ top: 6 })
            }
          }
          .width('100%')
          .padding(16)
          .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
          .backgroundColor('#EE111018')
          .borderRadius({ topLeft: 20, topRight: 20 })
          .border({ width: 0.75, color: '#2EFFFFFF' })
          .onClick(() => {})
        }
        .width('100%')
        .height('100%')
        .justifyContent(FlexAlign.End)
        .backgroundColor('#88000000')
        .onClick(() => { this.activeOutfit = undefined; })
      }

      if (this.showActorLocalCopy) {
        ActorLocalCopySheet({
          actorId: this.actorId,
          actorName: this.data.name,
          onClose: () => {
            this.showActorLocalCopy = false;
          }
        })
      }

      if (this.toast.length > 0) {
        Text(this.toast)
          .fontSize(12)
          .fontColor('#FFFFFF')
          .padding({ left: 16, right: 16, top: 8, bottom: 8 })
          .backgroundColor('#CC000000')
          .borderRadius(16)
          .position({ x: '50%', y: '88%' })
          .translate({ x: -40 })
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }
}
