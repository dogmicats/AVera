import { router } from '@kit.ArkUI';
import { setPageFullScreen } from '../common/PageFullscreen';
import { httpDelete, httpGet, httpPost, httpPut } from '../common/Http';
import { GalleryPhoto } from './DiscoverTab';
import { pageSession } from '../common/PageCache';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { Personalize } from '../common/Personalize';
import { DetailParams } from '../common/Types';
import { GlassBack, PageTitle } from '../view/GlassKit';

interface VisualChannelItem {
  id: number;
  name: string;
  prompt_text: string;
  tags?: string[];
  color_hint: string;
  is_builtin: boolean;
  source?: string;
  hidden?: boolean;
  cover: string;
  covers?: string[];
  preview_count: number;
}

interface ChannelStillItem {
  still_key: string;
  url: string;
  metadata_id: number;
  number: string;
  title: string;
  ratio?: number;
  score?: number;
  similarity?: number;
}

interface ChannelsResp {
  ok: boolean;
  items: VisualChannelItem[];
}

interface ChannelStillsResp {
  ok: boolean;
  items: ChannelStillItem[];
  hint?: string;
  message?: string;
}

interface SimilarStillsReq {
  still_url: string;
  metadata_id: number;
  limit: number;
}

interface VisionWarmState {
  running: boolean;
  mode: string;
  processed_films: number;
  processed_stills: number;
  target_films: number;
  current_number?: string;
  stills_per_sec?: number;
  eta_sec?: number;
  elapsed_sec?: number;
}

interface VisionStatusResp {
  ok: boolean;
  total_movies: number;
  movies_with_stills: number;
  indexed_movies: number;
  total_stills: number;
  vectorized_stills: number;
  progress_pct: number;
  warming: boolean;
  warm_state?: VisionWarmState;
}

interface VisualChannelsParams {
  channelId?: number;
  manage?: boolean;
  similarKey?: string;
  similarUrl?: string;
  similarMid?: number;
  similarLabel?: string;
  termId?: string;
  termName?: string;
}

interface LookbookPhoto {
  url: string;
}

interface LookbookSection {
  cards: LookbookCardItem[];
}

interface LookbookCardItem {
  works?: number;
  photos?: LookbookPhoto[];
  query?: LookbookActorsQuery;
  term?: string;
  id?: string;
  name?: string;
  count?: number;
  cover?: string;
  covers?: string[];
  image?: string;
}

interface LookbookBrowseResp {
  ok?: boolean;
  sections?: LookbookSection[];
  cards?: LookbookCardItem[];
  groups?: LookbookCardItem[];
}

interface LookbookActorCard {
  works?: number;
  photo_count?: number;
  actor_id?: number;
  id?: number;
  name: string;
  count?: number;
  film_count?: number;
  covers?: string[];
  avatar?: string;
}

interface LookbookActorsQuery {
  groups: string[][];
}

interface LookbookActorsPayload {
  view: string;
  sort: string;
  limit: number;
  offset: number;
  query: LookbookActorsQuery;
}

interface LookbookActorsResp {
  ok?: boolean;
  actors?: LookbookActorCard[];
  items?: LookbookActorCard[];
  total?: number;
}

function galleryThumb(raw: string, w: number = 480): string {
  if (!raw || raw.length === 0) {
    return '';
  }
  const base: string = Store.I.user.endsWith('/') ? Store.I.user.slice(0, -1) : Store.I.user;
  const rest: string = base.length > 0 && raw.startsWith(base) ? raw.substring(base.length) : raw;
  const rel: string = rest.startsWith('/') && !rest.startsWith('//') ? rest : '';
  const hasW: boolean = rel.indexOf('&w=') >= 0 || rel.indexOf('?w=') >= 0;
  // Legacy /img accepts a display width alongside the signed source.
  if (rel.startsWith('/img?')) {
    return Store.I.img(!hasW && w > 0 ? `${raw}${raw.endsWith('?') ? '' : '&'}w=${w}` : raw);
  }
  // The private gallery uses a 32-digit hexadecimal picture key, not a numeric ID.
  if (/^\/api\/v1\/gallery\/images\/[1-9][0-9]*\/[0-9a-f]{32}(?:\?|$)/.test(rel)) {
    const resize: boolean = !hasW && w > 0 && /^[^?#]+\?v=[0-9]+$/.test(rel);
    return Store.I.imgPlain(resize ? `${raw}&w=${w}` : raw);
  }
  return Store.I.img(raw);
}

/**
 * 画廊 2 列主题卡：真·无黑闪双层叠化轮播。
 *  1) URL 解析结果冻结在 srcA/srcB 中，不在 build() 里重复调 Store.I.img()，避免缓存落盘后 http->file 导致正在显示的图层瞬间清空黑屏；
 *  2) 严格等待 onComplete(ev) 且 ev.loadingStatus === 1（位图真正解码就绪）后再启动叠化，杜绝 loadingStatus=0 提前切走；
 *  3) 底层始终保持 opacity=1（zIndex=1），仅新图在顶层（zIndex=2）从 0→1 平滑叠化（650ms EaseInOut），彻底消除黑闪与暗角下沉。
 */
@Component
struct GalleryCrossfadeCard {
  @Prop title: string = '';
  @Prop source: string = 'curated';
  @Prop @Watch('onTickOrCovers') covers: string[] = [];
  @Prop fallbackCover: string = '';
  @Prop @Watch('onTickOrCovers') tick: number = 0;
  @Prop stagger: number = 0;
  onTap: () => void = () => {};

  @State private srcA: string = '';
  @State private srcB: string = '';
  @State private alphaA: number = 1;
  @State private alphaB: number = 0;
  @State private topIsB: boolean = false;
  private rawA: string = '';
  private rawB: string = '';
  private decodedA: boolean = false;
  private decodedB: boolean = false;
  private pendingSlot: string = '';

  private pool(): string[] {
    if (this.covers.length > 0) {
      return this.covers;
    }
    return this.fallbackCover.length > 0 ? [this.fallbackCover] : [];
  }

  aboutToAppear(): void {
    const list: string[] = this.pool();
    if (list.length > 0) {
      const firstRaw: string = list[this.stagger % list.length];
      this.rawA = firstRaw;
      this.srcA = galleryThumb(firstRaw, 480);
      this.alphaA = 1;
      this.topIsB = false;
      this.rawB = '';
      this.srcB = '';
      this.alphaB = 0;
      this.decodedA = false;
      this.decodedB = false;
      this.pendingSlot = '';
    }
  }

  private onTickOrCovers(): void {
    const list: string[] = this.pool();
    if (list.length === 0) {
      return;
    }
    if (this.srcA.length === 0 && this.srcB.length === 0) {
      const firstRaw: string = list[this.stagger % list.length];
      this.rawA = firstRaw;
      this.srcA = galleryThumb(firstRaw, 480);
      this.alphaA = 1;
      this.topIsB = false;
      return;
    }
    if (list.length <= 1) {
      return;
    }
    const targetRaw: string = list[(this.tick + this.stagger) % list.length];
    const currentRaw: string = this.topIsB ? this.rawB : this.rawA;
    if (targetRaw === currentRaw) {
      return;
    }
    if (!this.topIsB) {
      // 当前显示 A（顶层，不透明）；把新图放进底层 B 加载，解码完成后再切到顶层 0→1 叠化
      if (this.rawB === targetRaw && this.decodedB) {
        this.pendingSlot = '';
        this.alphaB = 0;
        this.topIsB = true;
        animateTo({ duration: 650, curve: Curve.EaseInOut }, () => {
          this.alphaB = 1;
        });
      } else {
        this.pendingSlot = 'B';
        this.decodedB = false;
        this.alphaB = 0;
        this.rawB = targetRaw;
        this.srcB = galleryThumb(targetRaw, 480);
      }
    } else {
      // 当前显示 B（顶层，不透明）；把新图放进底层 A 加载
      if (this.rawA === targetRaw && this.decodedA) {
        this.pendingSlot = '';
        this.alphaA = 0;
        this.topIsB = false;
        animateTo({ duration: 650, curve: Curve.EaseInOut }, () => {
          this.alphaA = 1;
        });
      } else {
        this.pendingSlot = 'A';
        this.decodedA = false;
        this.alphaA = 0;
        this.rawA = targetRaw;
        this.srcA = galleryThumb(targetRaw, 480);
      }
    }
  }

  private onLayerComplete(slot: string, loadingStatus: number): void {
    if (loadingStatus !== 1) {
      return;
    }
    if (slot === 'A') {
      this.decodedA = true;
      if (this.pendingSlot === 'A') {
        this.pendingSlot = '';
        this.alphaA = 0;
        this.topIsB = false;
        animateTo({ duration: 650, curve: Curve.EaseInOut }, () => {
          this.alphaA = 1;
        });
      }
    } else {
      this.decodedB = true;
      if (this.pendingSlot === 'B') {
        this.pendingSlot = '';
        this.alphaB = 0;
        this.topIsB = true;
        animateTo({ duration: 650, curve: Curve.EaseInOut }, () => {
          this.alphaB = 1;
        });
      }
    }
  }

  build() {
    Stack({ alignContent: Alignment.BottomStart }) {
      Column()
        .width('100%')
        .height(118)
        .borderRadius(14)
        .linearGradient({
          angle: 135,
          colors: [[Theme.CARD_HI, 0], ['#14121C', 1]]
        })
        .zIndex(0)

      if (this.srcA.length > 0) {
        Image(this.srcA)
          .width('100%')
          .height(118)
          .objectFit(ImageFit.Cover)
          .borderRadius(14)
          .opacity(this.alphaA)
          .zIndex(this.topIsB ? 1 : 2)
          .onComplete((ev) => {
            if (ev !== undefined && ev !== null) {
              this.onLayerComplete('A', ev.loadingStatus);
            }
          })
      }
      if (this.srcB.length > 0) {
        Image(this.srcB)
          .width('100%')
          .height(118)
          .objectFit(ImageFit.Cover)
          .borderRadius(14)
          .opacity(this.alphaB)
          .zIndex(this.topIsB ? 2 : 1)
          .onComplete((ev) => {
            if (ev !== undefined && ev !== null) {
              this.onLayerComplete('B', ev.loadingStatus);
            }
          })
      }

      Column()
        .width('100%')
        .height(118)
        .borderRadius(14)
        .linearGradient({
          angle: 180,
          colors: [['#00000000', 0.25], ['#D40B0B0F', 1.0]]
        })
        .zIndex(3)

      Text(this.title)
        .fontSize(14)
        .fontWeight(FontWeight.Bold)
        .fontColor('#FFFFFF')
        .maxLines(1)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .padding({ left: 11, right: 11, bottom: 10 })
        .zIndex(4)
    }
    .width('100%')
    .height(118)
    .border({ width: 0.6, color: '#24FFFFFF' })
    .borderRadius(14)
    .clip(true)
    .onClick(() => {
      this.onTap();
    })
  }
}

/** 画廊纯净剧照瓦片：画面零文字零按钮遮挡，轻点放大看大图，长按呼出「找类似 / 看大图 / 看影片」菜单。 */
@Component
struct GalleryStillTile {
  @Prop still: ChannelStillItem;
  @Prop ratio: number = 1.5;
  onImgSize: (w: number, h: number) => void = (_w: number, _h: number) => {};
  onZoom: () => void = () => {};
  onFindSimilar: () => void = () => {};
  onOpenFilm: () => void = () => {};

  @Builder
  StillMenu() {
    Menu() {
      MenuItem({ content: '找类似画面' })
        .onClick(() => { this.onFindSimilar(); })
      MenuItem({ content: '查看大图' })
        .onClick(() => { this.onZoom(); })
      if (this.still.metadata_id > 0) {
        MenuItem({ content: this.still.number.length > 0 ? `查看影片 · ${this.still.number}` : '查看所属影片' })
          .onClick(() => { this.onOpenFilm(); })
      }
    }
  }

  build() {
    Image(galleryThumb(this.still.url, 480))
      .width('100%')
      .aspectRatio(this.ratio)
      .objectFit(ImageFit.Cover)
      .borderRadius(10)
      .backgroundColor(Theme.CARD)
      .onComplete((ev) => {
        if (ev !== undefined && ev !== null && ev.width > 0 && ev.height > 0) {
          this.onImgSize(ev.width, ev.height);
        }
      })
      .onClick(() => {
        this.onZoom();
      })
      .bindContextMenu(this.StillMenu, ResponseType.LongPress)
  }
}

/**
 * 视觉频道画廊与管理页（Phase 4 完整版）：
 *  - 画廊视图：展示启用的视觉频道封面网格，点进剧照瀑布流与「类似画风」以图搜图；
 *  - 管理视图：实时查看全库剧照向量索引池覆盖率与预热进度（支持分批/全量预热与随时停止），
 *    并对频道执行新建、编辑名称/关键词、隐藏/恢复内置频道与删除自定义频道。
 */
@Entry
@Component
struct VisualChannelsPage {
  @State loading: boolean = false;
  @State manageMode: boolean = false;
  // 新版视觉画廊 · 造型墙模式（穿搭 / 外观 / 状态 / 场景 + 按演员看 3 图拼贴）
  @State galleryMode: string = 'lookbook'; // 'lookbook' | 'classic'
  @State lbView: string = 'outfit'; // 'outfit' | 'look' | 'state' | 'scene'
  @State lbCards: LookbookCardItem[] = [];
  @State lbLoading: boolean = false;
  @State lbError: string = '';
  @State lbTermId: string = '';
  @State lbTermName: string = '';
  @State lbActors: LookbookActorCard[] = [];
  @State lbActorsLoading: boolean = false;
  @State lbActorsError: string = '';
  @State lbSort: string = 'works'; // 'works' | 'favorite' | 'fresh'
  @State channels: VisualChannelItem[] = [];
  @State allChannels: VisualChannelItem[] = [];
  @State channelsError: string = '';
  private channelsInitialized: boolean = false;
  @State poolStatus: VisionStatusResp | undefined = undefined;
  @State activeChannel: VisualChannelItem | undefined = undefined;
  @State stills: ChannelStillItem[] = [];
  @State stillsLoading: boolean = false;
  @State stillsError: string = '';
  @State similarMode: boolean = false;
  @State similarTitle: string = '';

  @State showEdit: boolean = false;
  @State editId: number = 0; // 0 = 新建, >0 = 编辑
  @State editName: string = '';
  @State editPrompt: string = '';
  @State toast: string = '';
  @State measuredRatios: Record<string, number> = {};
  @State galleryTick: number = 0;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('amaneStillCols') stillCols: number = 2;
  private alive: boolean = true;
  private initChannelId: number = 0;
  private directSimilarEntry: boolean = false;
  private statusTimer: number = -1;
  private galleryTimer: number = -1;
  private toastTimer: number = -1;
  private pendingRatios: Record<string, number> = {};
  private ratioFlushTimer: number = -1;
  private lbCardsReqSeq: number = 0;
  private lbActorsReqSeq: number = 0;
  private channelsReqSeq: number = 0;
  private stillsReqSeq: number = 0;
  private lastChannelShuffle: boolean = false;
  private lastSimilarKey: string = '';
  private lastSimilarUrl: string = '';
  private lastSimilarMid: number = 0;
  private lastSimilarLabel: string = '';

  private pageSessionSig(): string {
    return `${pageSession()}|${Store.I.captureSession().accountEpoch}`;
  }

  private queueRatioUpdate(key: string, nr: number): void {
    const prev: number | undefined = this.measuredRatios[key];
    if (prev !== undefined && Math.abs(prev - nr) <= 0.08) {
      return;
    }
    this.pendingRatios[key] = nr;
    if (this.ratioFlushTimer >= 0) {
      return;
    }
    this.ratioFlushTimer = setTimeout(() => {
      this.ratioFlushTimer = -1;
      const pkeys: string[] = Object.keys(this.pendingRatios);
      if (pkeys.length === 0) {
        return;
      }
      const nextMap: Record<string, number> = {};
      const keys: string[] = Object.keys(this.measuredRatios);
      for (let k = 0; k < keys.length; k++) {
        nextMap[keys[k]] = this.measuredRatios[keys[k]];
      }
      for (let k = 0; k < pkeys.length; k++) {
        nextMap[pkeys[k]] = this.pendingRatios[pkeys[k]];
      }
      this.pendingRatios = {};
      this.measuredRatios = nextMap;
    }, 100);
  }

  private chCovers(ch: VisualChannelItem): string[] {
    if (ch.covers !== undefined && ch.covers.length > 0) {
      return ch.covers;
    }
    return ch.cover.length > 0 ? [ch.cover] : [];
  }

  private chActiveCover(ch: VisualChannelItem, idx: number): string {
    const list: string[] = this.chCovers(ch);
    if (list.length === 0) {
      return '';
    }
    return list[(this.galleryTick + idx) % list.length];
  }

  private chActiveIdx(ch: VisualChannelItem, idx: number): number {
    const list: string[] = this.chCovers(ch);
    return list.length <= 1 ? 0 : (this.galleryTick + idx) % list.length;
  }

  @State veNeedOnboard: boolean = false;
  @State veTierLabel: string = '';
  @State veFreeMb: number = 0;

  private wfColsTemplate(): string {
    const n: number = Personalize.clampStills(this.stillCols);
    let t: string = '';
    for (let i = 0; i < n; i++) {
      t += (i === 0 ? '1fr' : ' 1fr');
    }
    return t;
  }

  private stillRatioOf(st: ChannelStillItem): number {
    const mr: number | undefined = this.measuredRatios[st.still_key];
    let r: number = (mr !== undefined && mr > 0) ? mr : (st.ratio !== undefined && st.ratio > 0 ? st.ratio : 1.5);
    return Math.min(2.6, Math.max(0.45, r));
  }

  aboutToAppear(): void {
    this.alive = true;
    setPageFullScreen(getContext(this), true);
    const p = router.getParams() as VisualChannelsParams;
    let initSimKey: string = '';
    let initSimUrl: string = '';
    let initSimMid: number = 0;
    let initSimLabel: string = '';
    if (p !== undefined && p !== null) {
      if (p.channelId !== undefined && Number(p.channelId) > 0) {
        this.initChannelId = Number(p.channelId);
        this.galleryMode = 'classic';
      }
      if (p.manage === true) {
        this.manageMode = true;
        this.galleryMode = 'classic';
      }
      if (p.termId !== undefined && p.termId.length > 0) {
        this.lbTermId = p.termId;
        this.lbTermName = p.termName !== undefined && p.termName.length > 0 ? p.termName : p.termId;
        this.galleryMode = 'lookbook';
      }
      if (p.similarKey !== undefined && p.similarKey.length > 0) {
        initSimKey = p.similarKey;
      }
      if (p.similarUrl !== undefined && p.similarUrl.length > 0) {
        initSimUrl = p.similarUrl;
      }
      if (p.similarMid !== undefined && Number(p.similarMid) > 0) {
        initSimMid = Number(p.similarMid);
      }
      if (p.similarLabel !== undefined && p.similarLabel.length > 0) {
        initSimLabel = p.similarLabel;
      }
    }
    if (initSimKey.length > 0 || initSimUrl.length > 0) {
      this.directSimilarEntry = true;
      this.findSimilarByRef(initSimKey, initSimUrl, initSimMid, initSimLabel);
    } else {
      const hasInitChannel: boolean = this.initChannelId > 0;
      if (hasInitChannel) {
        const targetId: number = this.initChannelId;
        this.initChannelId = 0;
        // 直接并行拉取目标频道剧照，不再干等全量频道列表返回后再串行请求！
        const placeholder: VisualChannelItem = {
          id: targetId, name: '画廊', prompt_text: '', tags: [], color_hint: '',
          is_builtin: false, cover: '', preview_count: 0
        };
        this.openChannel(placeholder, false);
      }
      if (this.galleryMode === 'classic' || this.manageMode || hasInitChannel) {
        this.channelsInitialized = true;
        this.loadChannels();
      }
      if (this.galleryMode !== 'classic') {
        if (this.lbTermId.length > 0) {
          this.loadLookbookActors(this.lbTermId, this.lbSort);
        } else {
          this.loadLookbookCards(this.lbView);
        }
      }
    }
    if (this.galleryTimer < 0) {
      this.galleryTimer = setInterval(() => {
        if (this.activeChannel === undefined && !this.similarMode && !this.manageMode) {
          this.galleryTick = this.galleryTick + 1;
        }
      }, 4000);
    }
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
    this.probeVisionOnboarding();
  }

  private async probeVisionOnboarding(): Promise<void> {
    const sess: string = this.pageSessionSig();
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/user/vision/engine?onboarding_only=1`, Store.I.token);
      if (!this.alive || this.pageSessionSig() !== sess) {
        return;
      }
      const obj = JSON.parse(raw) as Record<string, Object>;
      this.veNeedOnboard = obj.need_onboarding === true;
      this.veFreeMb = Number(obj.free_mb || 0);
      const hw = obj.hardware as Record<string, Object> | undefined;
      if (hw !== undefined && hw !== null) {
        this.veTierLabel = hw.best_tier_label !== undefined ? String(hw.best_tier_label) : '';
      }
    } catch (_e) {
      // ignore
    }
  }

  private async dismissVisionOnboard(): Promise<void> {
    this.veNeedOnboard = false;
    try {
      await httpPost(`${Store.I.user}/api/user/vision/engine/onboard-dismiss`, Store.I.token, '{}', 8000);
    } catch (_e) {
      // ignore
    }
  }

  private fmtEta(sec: number): string {
    if (sec <= 0) {
      return '计算中…';
    }
    if (sec < 60) {
      return `${sec} 秒`;
    }
    const m: number = Math.floor(sec / 60);
    const s: number = sec % 60;
    return m >= 60 ? `${Math.floor(m / 60)} 时 ${m % 60} 分` : `${m} 分 ${s} 秒`;
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.lbCardsReqSeq++;
    this.lbActorsReqSeq++;
    this.channelsReqSeq++;
    this.stillsReqSeq++;
    this.lastSimilarKey = '';
    this.lastSimilarUrl = '';
    this.lastSimilarMid = 0;
    this.lastSimilarLabel = '';
    this.stopStatusPoll();
    if (this.galleryTimer >= 0) {
      clearInterval(this.galleryTimer);
      this.galleryTimer = -1;
    }
    if (this.ratioFlushTimer >= 0) {
      clearTimeout(this.ratioFlushTimer);
      this.ratioFlushTimer = -1;
    }
    if (this.toastTimer >= 0) {
      clearTimeout(this.toastTimer);
      this.toastTimer = -1;
    }
  }

  private ensureLookbookCardsLoaded(): void {
    if (this.galleryMode !== 'classic' && this.lbTermId.length === 0 && this.lbCards.length === 0 && !this.lbLoading && this.lbError.length === 0) {
      this.loadLookbookCards(this.lbView);
    }
  }
  private async loadLookbookCards(view: string): Promise<void> {
    const reqSeq: number = ++this.lbCardsReqSeq;
    const sess: string = this.pageSessionSig();
    this.lbLoading = true;
    this.lbError = '';
    this.lbCards = [];
    try {
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/gallery/browse`,
        Store.I.token,
        JSON.stringify({ view: view, limit: 36 }),
        15000
      );
      if (!this.alive || this.lbCardsReqSeq !== reqSeq || this.pageSessionSig() !== sess || this.lbView !== view) {
        return;
      }
      const res: LookbookBrowseResp = JSON.parse(raw) as LookbookBrowseResp;
      if (res.ok === false) {
        throw new Error('画廊主题请求失败');
      }
      const list: LookbookCardItem[] = [];
      if (Array.isArray(res.sections)) {
        // 造型墙的卡片 ID 是收藏句柄。查人物必须取单主题的真实检索词。
        for (const section of res.sections) {
          if (!Array.isArray(section.cards)) {
            throw new Error('画廊分区数据不完整');
          }
          for (const card of section.cards) {
            const query: LookbookActorsQuery | undefined = card.query;
            if (query === undefined || !Array.isArray(query.groups) || query.groups.length !== 1 ||
              !Array.isArray(query.groups[0]) || query.groups[0].length !== 1 ||
              typeof query.groups[0][0] !== 'string' || query.groups[0][0].length === 0) {
              throw new Error('画廊主题缺少检索词');
            }
            card.term = query.groups[0][0];
            card.count = card.works;
            if (Array.isArray(card.photos) && card.photos.length > 0) {
              card.cover = card.photos[0].url;
            }
            list.push(card);
          }
        }
        this.lbCards = list;
      } else if (Array.isArray(res.cards)) {
        this.lbCards = res.cards;
      } else if (Array.isArray(res.groups)) {
        this.lbCards = res.groups;
      } else {
        throw new Error('画廊主题数据不完整');
      }
      this.lbError = '';
    } catch (_err) {
      if (!this.alive || this.lbCardsReqSeq !== reqSeq || this.pageSessionSig() !== sess || this.lbView !== view) {
        return;
      }
      this.lbCards = [];
      this.lbError = '加载主题失败，请点击重试';
    } finally {
      if (this.alive && this.lbCardsReqSeq === reqSeq) {
        this.lbLoading = false;
      }
    }
  }

  private async loadLookbookActors(termId: string, sort: string): Promise<void> {
    const reqSeq: number = ++this.lbActorsReqSeq;
    const sess: string = this.pageSessionSig();
    const viewAtStart: string = this.lbView;
    this.lbActorsLoading = true;
    this.lbActorsError = '';
    this.lbActors = [];
    try {
      const q: LookbookActorsQuery = { groups: [[termId]] };
      const payload: LookbookActorsPayload = {
        view: viewAtStart,
        sort: sort,
        limit: 36,
        offset: 0,
        query: q
      };
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/gallery/actors`,
        Store.I.token,
        JSON.stringify(payload),
        18000
      );
      if (!this.alive || this.lbActorsReqSeq !== reqSeq || this.pageSessionSig() !== sess ||
        this.lbTermId !== termId || this.lbView !== viewAtStart || this.lbSort !== sort) {
        return;
      }
      const res: LookbookActorsResp = JSON.parse(raw) as LookbookActorsResp;
      if (res.ok === false || (!Array.isArray(res.actors) && !Array.isArray(res.items))) {
        throw new Error('画廊人物数据不完整');
      }
      const actors: LookbookActorCard[] = Array.isArray(res.actors) ? res.actors : (res.items ?? []);
      for (const actor of actors) {
        actor.film_count = actor.film_count ?? actor.works;
        actor.count = actor.count ?? actor.photo_count;
      }
      this.lbActors = actors;
      this.lbActorsError = '';
    } catch (_err) {
      if (!this.alive || this.lbActorsReqSeq !== reqSeq || this.pageSessionSig() !== sess ||
        this.lbTermId !== termId || this.lbView !== viewAtStart || this.lbSort !== sort) {
        return;
      }
      this.lbActors = [];
      this.lbActorsError = '加载人物失败，请点击重试';
    } finally {
      if (this.alive && this.lbActorsReqSeq === reqSeq) {
        this.lbActorsLoading = false;
      }
    }
  }

  private lbCardCover(c: LookbookCardItem): string {
    if (c.covers !== undefined && c.covers.length > 0 && c.covers[0].length > 0) {
      return galleryThumb(c.covers[0], 480);
    }
    if (c.cover !== undefined && c.cover.length > 0) {
      return galleryThumb(c.cover, 480);
    }
    if (c.image !== undefined && c.image.length > 0) {
      return galleryThumb(c.image, 480);
    }
    return '';
  }

  onBackPress(): boolean {
    if (this.lbTermId.length > 0) {
      this.lbActorsReqSeq++;
      this.lbActorsLoading = false;
      this.lbActorsError = '';
      this.lbTermId = '';
      this.lbTermName = '';
      this.lbActors = [];
      this.ensureLookbookCardsLoaded();
      return true;
    }
    if (this.showEdit) {
      this.showEdit = false;
      return true;
    }
    if (this.similarMode) {
      if (this.directSimilarEntry && this.activeChannel === undefined) {
        return false;
      }
      if (this.activeChannel !== undefined) {
        this.openChannel(this.activeChannel);
      } else {
        this.stillsReqSeq++;
        this.stillsLoading = false;
        this.stillsError = '';
        this.similarMode = false;
        this.similarTitle = '';
        this.stills = [];
      }
      return true;
    }
    if (this.activeChannel !== undefined) {
      this.stillsReqSeq++;
      this.stillsLoading = false;
      this.stillsError = '';
      this.activeChannel = undefined;
      this.stills = [];
      return true;
    }
    if (this.manageMode) {
      this.manageMode = false;
      return true;
    }
    return false;
  }

  private stopStatusPoll(): void {
    if (this.statusTimer >= 0) {
      clearTimeout(this.statusTimer);
      this.statusTimer = -1;
    }
  }

  private flash(msg: string): void {
    if (!this.alive) {
      return;
    }
    this.toast = msg;
    if (this.toastTimer >= 0) {
      clearTimeout(this.toastTimer);
    }
    this.toastTimer = setTimeout(() => {
      this.toastTimer = -1;
      if (this.alive) {
        this.toast = '';
      }
    }, 2200);
  }

  private async loadChannels(): Promise<void> {
    const reqSeq: number = ++this.channelsReqSeq;
    const sess: string = this.pageSessionSig();
    this.loading = true;
    this.channelsError = '';
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/user/visual-channels?include_hidden=1`, Store.I.token);
      if (!this.alive || this.channelsReqSeq !== reqSeq || this.pageSessionSig() !== sess) {
        return;
      }
      const data = JSON.parse(raw) as ChannelsResp;
      if (data.ok === false || !Array.isArray(data.items)) {
        throw new Error('画廊数据不完整');
      }
      const all: VisualChannelItem[] = data.items;
      this.allChannels = all;
      const vis: VisualChannelItem[] = [];
      for (let i = 0; i < all.length; i++) {
        if (all[i].hidden !== true) {
          vis.push(all[i]);
        }
      }
      this.channels = vis;
      this.channelsError = '';
      if (this.activeChannel !== undefined) {
        for (let i = 0; i < all.length; i++) {
          if (all[i].id === this.activeChannel.id) {
            this.activeChannel = all[i];
            break;
          }
        }
      }
    } catch (e) {
      if (!this.alive || this.channelsReqSeq !== reqSeq || this.pageSessionSig() !== sess) {
        return;
      }
      this.channelsError = '加载视觉频道失败，请点击重试';
      this.flash('加载视觉频道失败');
    } finally {
      if (this.alive && this.channelsReqSeq === reqSeq) {
        this.loading = false;
      }
    }
  }

  private async loadPoolStatus(): Promise<void> {
    if (!Store.I.ready || !this.alive) {
      return;
    }
    const sess: string = this.pageSessionSig();
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/user/vision/status`, Store.I.token);
      if (!this.alive || this.pageSessionSig() !== sess) {
        return;
      }
      const data = JSON.parse(raw) as VisionStatusResp;
      this.poolStatus = data;
      this.stopStatusPoll();
      if (data.warming && this.alive) {
        this.statusTimer = setTimeout(() => {
          if (this.alive) {
            this.loadPoolStatus();
          }
        }, 1800);
      }
    } catch (e) {
      // 静默忽略
    }
  }

  private async openChannel(ch: VisualChannelItem, shuffle: boolean = false): Promise<void> {
    const reqSeq: number = ++this.stillsReqSeq;
    const sess: string = this.pageSessionSig();
    this.lastChannelShuffle = shuffle;
    this.manageMode = false;
    this.activeChannel = ch;
    this.similarMode = false;
    this.stillsLoading = true;
    this.stillsError = '';
    this.stills = [];
    try {
      const raw: string = await httpGet(
        `${Store.I.user}/api/user/visual-channels/${ch.id}/stills?limit=60&shuffle=${shuffle ? 1 : 0}`, Store.I.token);
      if (!this.alive || this.stillsReqSeq !== reqSeq || this.pageSessionSig() !== sess ||
        this.similarMode || this.activeChannel === undefined || this.activeChannel.id !== ch.id) {
        return;
      }
      const data = JSON.parse(raw) as ChannelStillsResp;
      if (data.ok === false || !Array.isArray(data.items)) {
        throw new Error('画廊数据不完整');
      }
      this.stills = data.items;
      this.stillsError = '';
    } catch (e) {
      if (!this.alive || this.stillsReqSeq !== reqSeq || this.pageSessionSig() !== sess ||
        this.similarMode || this.activeChannel === undefined || this.activeChannel.id !== ch.id) {
        return;
      }
      this.stills = [];
      this.stillsError = '加载主题剧照失败，请点击重试';
      this.flash('加载主题剧照失败');
    } finally {
      if (this.alive && this.stillsReqSeq === reqSeq) {
        this.stillsLoading = false;
      }
    }
  }

  private async findSimilar(st: ChannelStillItem): Promise<void> {
    await this.findSimilarByRef(st.still_key, st.url, st.metadata_id, st.number);
  }

  private async findSimilarByRef(key: string, url: string, mid: number, label: string): Promise<void> {
    const reqSeq: number = ++this.stillsReqSeq;
    const sess: string = this.pageSessionSig();
    this.lastSimilarKey = key;
    this.lastSimilarUrl = url;
    this.lastSimilarMid = mid;
    this.lastSimilarLabel = label;
    this.manageMode = false;
    this.similarMode = true;
    this.similarTitle = label.length > 0 ? `类似画面 · ${label}` : '类似画面';
    this.stillsLoading = true;
    this.stillsError = '';
    this.stills = [];
    try {
      const req: SimilarStillsReq = { still_url: url, metadata_id: mid, limit: 36 };
      const raw: string = await httpPost(
        `${Store.I.user}/api/user/stills/similar`, Store.I.token, JSON.stringify(req));
      if (!this.alive || this.stillsReqSeq !== reqSeq || this.pageSessionSig() !== sess || !this.similarMode) {
        return;
      }
      const data = JSON.parse(raw) as ChannelStillsResp;
      if (data.ok === false || !Array.isArray(data.items)) {
        throw new Error('画廊数据不完整');
      }
      const items: ChannelStillItem[] = data.items;
      for (let i: number = 0; i < items.length; i++) {
        const it: ChannelStillItem = items[i];
        if (!it.still_key) {
          it.still_key = `${it.metadata_id}:${it.url}`;
        }
      }
      this.stills = items;
      this.stillsError = '';
      const hintStr: string = data.hint ? data.hint : (data.message ? data.message : '');
      if (this.stills.length === 0 && hintStr.length > 0) {
        this.flash(hintStr);
      }
    } catch (e) {
      if (!this.alive || this.stillsReqSeq !== reqSeq || this.pageSessionSig() !== sess || !this.similarMode) {
        return;
      }
      this.stills = [];
      this.stillsError = '类似画面检索失败，请点击重试';
      this.flash('类似画面检索失败');
    } finally {
      if (this.alive && this.stillsReqSeq === reqSeq) {
        this.stillsLoading = false;
      }
    }
  }

  private openStillViewer(startIdx: number): void {
    const urls: string[] = [];
    const metaIds: number[] = [];
    const stillKeys: string[] = [];
    const numbers: string[] = [];
    for (let i = 0; i < this.stills.length; i++) {
      urls.push(this.stills[i].url);
      metaIds.push(this.stills[i].metadata_id);
      stillKeys.push(this.stills[i].still_key);
      numbers.push(this.stills[i].number);
    }
    router.pushUrl({
      url: 'pages/ImageViewerPage',
      params: {
        urls: urls,
        index: startIdx,
        title: this.headerTitle(),
        metaIds: metaIds,
        stillKeys: stillKeys,
        numbers: numbers
      }
    });
  }

  private async startWarm(mode: string, limit: number): Promise<void> {
    try {
      await httpPost(`${Store.I.user}/api/user/vision/warm`, Store.I.token,
        JSON.stringify({ mode: mode, limit: limit }));
      this.flash(mode === 'all' ? '已启动全库温和预热（可随时停止）' : `已启动批量预热（${limit} 部）`);
      setTimeout(() => { this.loadPoolStatus(); }, 800);
    } catch (e) {
      this.flash('预热启动失败');
    }
  }

  private async stopWarm(): Promise<void> {
    try {
      await httpPost(`${Store.I.user}/api/user/vision/warm/stop`, Store.I.token, '{}');
      this.flash('正在停止后台预热');
      setTimeout(() => { this.loadPoolStatus(); }, 1000);
    } catch (e) {
      this.flash('停止失败');
    }
  }

  private openCreate(): void {
    this.editId = 0;
    this.editName = '';
    this.editPrompt = '';
    this.showEdit = true;
  }

  private openEdit(ch: VisualChannelItem): void {
    this.editId = ch.id;
    this.editName = ch.name;
    this.editPrompt = ch.prompt_text;
    this.showEdit = true;
  }

  private async saveChannel(): Promise<void> {
    const nm: string = this.editName.trim();
    const pr: string = this.editPrompt.trim();
    if (nm.length === 0) {
      this.flash('请输入频道名称');
      return;
    }
    try {
      if (this.editId > 0) {
        await httpPut(`${Store.I.user}/api/user/visual-channels/${this.editId}`, Store.I.token,
          JSON.stringify({ name: nm, prompt_text: pr }));
        this.flash('频道已更新');
      } else {
        await httpPost(`${Store.I.user}/api/user/visual-channels`, Store.I.token,
          JSON.stringify({ name: nm, prompt_text: pr }));
        this.flash('频道已创建');
      }
      this.showEdit = false;
      this.loadChannels();
    } catch (e) {
      this.flash('保存失败');
    }
  }

  private async toggleHidden(ch: VisualChannelItem): Promise<void> {
    try {
      const nextHidden: boolean = ch.hidden !== true;
      await httpPut(`${Store.I.user}/api/user/visual-channels/${ch.id}`, Store.I.token,
        JSON.stringify({ hidden: nextHidden }));
      this.flash(nextHidden ? `已隐藏「${ch.name}」` : `已恢复「${ch.name}」`);
      this.loadChannels();
    } catch (e) {
      this.flash('操作失败');
    }
  }

  private async deleteChannel(ch: VisualChannelItem): Promise<void> {
    try {
      await httpDelete(`${Store.I.user}/api/user/visual-channels/${ch.id}`, Store.I.token);
      this.flash(ch.is_builtin ? `已隐藏「${ch.name}」` : `已删除「${ch.name}」`);
      this.loadChannels();
    } catch (e) {
      this.flash('删除失败');
    }
  }

  private goBack(): void {
    if (this.similarMode && this.activeChannel !== undefined) {
      this.openChannel(this.activeChannel);
      return;
    }
    if (this.similarMode && this.directSimilarEntry) {
      router.back();
      return;
    }
    if (this.activeChannel !== undefined || this.similarMode) {
      this.stillsReqSeq++;
      this.stillsLoading = false;
      this.stillsError = '';
      this.activeChannel = undefined;
      this.similarMode = false;
      this.stills = [];
      return;
    }
    if (this.manageMode) {
      this.manageMode = false;
      return;
    }
    router.back();
  }

  private headerTitle(): string {
    if (this.similarMode) {
      return this.similarTitle;
    }
    if (this.activeChannel !== undefined) {
      return this.activeChannel.name;
    }
    if (this.manageMode) {
      return '画廊管理';
    }
    return '画廊';
  }

  @Builder
  ManageView() {
    Scroll() {
      Column({ space: 14 }) {
        // 频道清单管理（剧照索引已统一归口至「设置 → AI 与智能分析 → 语义视觉引擎」）
        Column({ space: 8 }) {
          Row() {
            Text(`频道管理（共 ${this.allChannels.length} 个）`)
              .fontSize(14)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
            Blank()
            Text('+ 新建频道')
              .fontSize(11.5)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ON_ACCENT)
              .padding({ left: 11, right: 11, top: 5, bottom: 5 })
              .backgroundColor(Theme.ACCENT)
              .borderRadius(11)
              .onClick(() => { this.openCreate(); })
          }
          .width('100%')

          if (this.loading && this.allChannels.length === 0) {
            Row() {
              LoadingProgress().width(22).height(22).color(Theme.ACCENT)
            }
            .width('100%')
            .justifyContent(FlexAlign.Center)
            .padding({ top: 18, bottom: 18 })
          } else if (this.channelsError.length > 0 && this.allChannels.length === 0) {
            Column({ space: 8 }) {
              Text(this.channelsError)
                .fontSize(12.5)
                .fontColor(Theme.TEXT_DIM)
              Text('重试')
                .fontSize(12)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ACCENT_INK)
                .padding({ left: 14, right: 14, top: 6, bottom: 6 })
                .backgroundColor(Theme.accentAlpha(0.18))
                .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                .borderRadius(12)
                .onClick(() => {
                  this.loadChannels();
                })
            }
            .width('100%')
            .alignItems(HorizontalAlign.Center)
            .padding({ top: 18, bottom: 18 })
          }

          ForEach(this.allChannels, (ch: VisualChannelItem) => {
            Row({ space: 10 }) {
              // 左侧封面 + 标题描述区整体可点：在画廊管理页也能直接点进该画廊剧照瀑布流
              Row({ space: 10 }) {
                if (ch.cover.length > 0) {
                  Image(galleryThumb(ch.cover, 240))
                    .width(52)
                    .height(38)
                    .objectFit(ImageFit.Cover)
                    .borderRadius(7)
                    .opacity(ch.hidden === true ? 0.35 : 1)
                } else {
                  Column()
                    .width(52)
                    .height(38)
                    .borderRadius(7)
                    .backgroundColor(Theme.BG_RAISED)
                }
                Column({ space: 2 }) {
                  Row({ space: 6 }) {
                    Text(ch.name)
                      .fontSize(13)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(ch.hidden === true ? Theme.TEXT_FAINT : Theme.TEXT)
                      .maxLines(1)
                      .textOverflow({ overflow: TextOverflow.Ellipsis })
                    Text(ch.is_builtin ? '内置' : '自定义')
                      .fontSize(9)
                      .fontColor(ch.is_builtin ? Theme.TEXT_FAINT : Theme.ACCENT_INK)
                      .padding({ left: 5, right: 5, top: 1, bottom: 1 })
                      .backgroundColor('#18FFFFFF')
                      .borderRadius(5)
                    if (ch.hidden === true) {
                      Text('已隐藏')
                        .fontSize(9)
                        .fontColor(Theme.GOLD)
                    }
                  }
                  Text(ch.prompt_text)
                    .fontSize(10.5)
                    .fontColor(Theme.TEXT_FAINT)
                    .maxLines(1)
                    .textOverflow({ overflow: TextOverflow.Ellipsis })
                }
                .alignItems(HorizontalAlign.Start)
                .layoutWeight(1)
              }
              .layoutWeight(1)
              .alignItems(VerticalAlign.Center)
              .onClick(() => {
                this.openChannel(ch);
              })

              if (!ch.is_builtin) {
                Text('编辑')
                  .fontSize(11)
                  .fontColor(Theme.ACCENT_INK)
                  .padding({ left: 8, right: 8, top: 5, bottom: 5 })
                  .backgroundColor('#1AFFFFFF')
                  .borderRadius(8)
                  .onClick(() => { this.openEdit(ch); })
              }

              if (ch.is_builtin) {
                Text(ch.hidden === true ? '显示' : '隐藏')
                  .fontSize(11)
                  .fontColor(ch.hidden === true ? '#6EE7B7' : Theme.TEXT_DIM)
                  .padding({ left: 8, right: 8, top: 5, bottom: 5 })
                  .backgroundColor('#14FFFFFF')
                  .borderRadius(8)
                  .onClick(() => { this.toggleHidden(ch); })
              } else {
                Text('删除')
                  .fontSize(11)
                  .fontColor('#FF7875')
                  .padding({ left: 8, right: 8, top: 5, bottom: 5 })
                  .backgroundColor('#1FFF4D4F')
                  .borderRadius(8)
                  .onClick(() => { this.deleteChannel(ch); })
              }
            }
            .width('100%')
            .padding(9)
            .backgroundColor(Theme.BG_RAISED)
            .borderRadius(11)
            .alignItems(VerticalAlign.Center)
          }, (ch: VisualChannelItem) => `mch-${ch.id}-${ch.hidden === true ? 1 : 0}-${ch.name}`)
        }
        .width('100%')
        .padding(14)
        .backgroundColor(Theme.CARD)
        .borderRadius(14)
        .alignItems(HorizontalAlign.Start)

        Blank().height(36)
      }
      .width('100%')
      .padding({ left: 14, right: 14 })
    }
    .layoutWeight(1)
    .scrollBar(BarState.Off)
  }

  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      Column() {
        Row({ space: 8 }) {
          GlassBack({
            scrim: true,
            onTap: () => { this.goBack(); }
          })
          PageTitle({ text: this.headerTitle(), fs: 18 })
          Blank()
          if (this.activeChannel === undefined && !this.similarMode) {
            Text(this.manageMode ? '完成' : '管理')
              .fontSize(12)
              .fontWeight(FontWeight.Medium)
              .fontColor(this.manageMode ? Theme.ON_ACCENT : Theme.ACCENT_INK)
              .padding({ left: 12, right: 12, top: 6, bottom: 6 })
              .backgroundColor(this.manageMode ? Theme.ACCENT : Theme.accentAlpha(0.18))
              .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
              .borderRadius(13)
              .onClick(() => {
                this.manageMode = !this.manageMode;
                if (this.manageMode && !this.channelsInitialized && !this.loading &&
                  this.channels.length === 0 && this.allChannels.length === 0 && this.channelsError.length === 0) {
                  this.channelsInitialized = true;
                  this.loadChannels();
                }
              })
            if (!this.manageMode) {
              Text('+ 新建')
                .fontSize(11.5)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ON_ACCENT)
                .padding({ left: 11, right: 11, top: 6, bottom: 6 })
                .backgroundColor(Theme.ACCENT)
                .borderRadius(13)
                .onClick(() => { this.openCreate(); })
            }
          } else if (this.activeChannel !== undefined && !this.similarMode) {
            Text('换一批')
              .fontSize(11.5)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .padding({ left: 11, right: 11, top: 6, bottom: 6 })
              .backgroundColor(Theme.accentAlpha(0.18))
              .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
              .borderRadius(13)
              .onClick(() => {
                if (this.activeChannel !== undefined) {
                  this.openChannel(this.activeChannel, true);
                }
              })
          }
        }
        .width('100%')
        .padding({ left: 14, right: 14, top: this.topInset + 8, bottom: 10 })
        .alignItems(VerticalAlign.Center)

        if (this.manageMode && this.activeChannel === undefined && !this.similarMode) {
          this.ManageView()
        } else if (this.activeChannel === undefined && !this.similarMode) {
          Column({ space: 10 }) {
              if (this.veNeedOnboard) {
                Column({ space: 8 }) {
                  Row({ space: 10 }) {
                    Stack() {
                      SymbolGlyph($r('sys.symbol.wand_and_stars'))
                        .fontSize(16)
                        .fontColor(['#E9D5FF'])
                    }
                    .width(34)
                    .height(34)
                    .borderRadius(10)
                    .linearGradient({
                      angle: 135,
                      colors: [[Theme.ACCENT, 0.0], ['#8B5CF6', 1.0]]
                    })
                    Column({ space: 2 }) {
                      Text('升级高精度画面识别引擎')
                        .fontSize(13)
                        .fontWeight(FontWeight.Bold)
                        .fontColor(Theme.TEXT)
                      Text(`你的 NAS 硬件支持升级，下载约 430~765 MB 本地模型即可显著提升画廊归类与「找类似画面」精准度，随时可卸载`)
                        .fontSize(10.5)
                        .fontColor(Theme.TEXT_DIM)
                        .lineHeight(15)
                    }
                    .alignItems(HorizontalAlign.Start)
                    .layoutWeight(1)
                  }
                  .width('100%')
                  .alignItems(VerticalAlign.Top)

                  Row({ space: 8 }) {
                    Text('前往了解并决定 ›')
                      .fontSize(11.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor('#FFFFFF')
                      .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                      .backgroundColor(Theme.ACCENT)
                      .borderRadius(12)
                      .onClick(() => {
                        router.pushUrl({ url: 'pages/SettingsAiPage', params: { focus: 'vision' } });
                      })
                    Text('暂不下载，继续使用内置模式')
                      .fontSize(11)
                      .fontColor(Theme.TEXT_DIM)
                      .padding({ left: 10, right: 10, top: 6, bottom: 6 })
                      .backgroundColor('#18FFFFFF')
                      .borderRadius(12)
                      .onClick(() => {
                        this.dismissVisionOnboard();
                      })
                  }
                  .width('100%')
                }
                .width('100%')
                .padding(12)
                .backgroundColor(Theme.CARD)
                .linearGradient({
                  angle: 135,
                  colors: [[Theme.accentAlpha(0.14), 0.0], ['#00000000', 0.72]]
                })
                .borderRadius(14)
                .border({ width: 0.75, color: Theme.inkAlpha(0.32) })
                .margin({ left: 14, right: 14 })
              }

              // 顶部模式条：造型墙（穿搭/外观/状态/场景）vs 经典频道
              Row({ space: 6 }) {
                Text('造型墙')
                  .fontSize(12)
                  .fontWeight(this.galleryMode === 'lookbook' ? FontWeight.Bold : FontWeight.Normal)
                  .fontColor(this.galleryMode === 'lookbook' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .padding({ left: 11, right: 11, top: 5, bottom: 5 })
                  .backgroundColor(this.galleryMode === 'lookbook' ? Theme.ACCENT : Theme.CARD)
                  .borderRadius(12)
                  .onClick(() => {
                    this.galleryMode = 'lookbook';
                    this.ensureLookbookCardsLoaded();
                  })
                Text('经典频道')
                  .fontSize(12)
                  .fontWeight(this.galleryMode === 'classic' ? FontWeight.Bold : FontWeight.Normal)
                  .fontColor(this.galleryMode === 'classic' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .padding({ left: 11, right: 11, top: 5, bottom: 5 })
                  .backgroundColor(this.galleryMode === 'classic' ? Theme.ACCENT : Theme.CARD)
                  .borderRadius(12)
                  .onClick(() => {
                    this.galleryMode = 'classic';
                    if (!this.channelsInitialized && !this.loading &&
                      this.channels.length === 0 && this.allChannels.length === 0 && this.channelsError.length === 0) {
                      this.channelsInitialized = true;
                      this.loadChannels();
                    }
                  })
                Blank()
                if (this.galleryMode === 'lookbook' && this.lbTermId.length > 0) {
                  Text('‹ 全部主题')
                    .fontSize(11.5)
                    .fontColor(Theme.ACCENT_INK)
                    .onClick(() => {
                      this.lbActorsReqSeq++;
                      this.lbActorsLoading = false;
                      this.lbActorsError = '';
                      this.lbTermId = '';
                      this.lbTermName = '';
                      this.lbActors = [];
                      this.ensureLookbookCardsLoaded();
                    })
                }
              }
              .width('100%')
              .padding({ left: 14, right: 14 })

              if (this.galleryMode === 'lookbook' && this.lbTermId.length === 0) {
                Row({ space: 6 }) {
                  ForEach([['outfit', '穿搭'], ['look', '外观'], ['state', '状态'], ['scene', '场景']], (pair: string[]) => {
                    Text(pair[1])
                      .fontSize(11.5)
                      .fontWeight(this.lbView === pair[0] ? FontWeight.Bold : FontWeight.Normal)
                      .fontColor(this.lbView === pair[0] ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                      .padding({ left: 11, right: 11, top: 5, bottom: 5 })
                      .backgroundColor(this.lbView === pair[0] ? Theme.accentAlpha(0.22) : Theme.CARD)
                      .borderRadius(12)
                      .onClick(() => {
                        if (this.lbView !== pair[0]) {
                          this.lbView = pair[0];
                          this.loadLookbookCards(pair[0]);
                        }
                      })
                  }, (pair: string[]) => `lbv-${pair[0]}`)
                }
                .width('100%')
                .padding({ left: 14, right: 14 })

                if (this.lbLoading) {
                  Column() {
                    LoadingProgress().width(26).height(26).color(Theme.ACCENT)
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else if (this.lbError.length > 0) {
                  Column({ space: 10 }) {
                    Text(this.lbError)
                      .fontSize(13)
                      .fontColor(Theme.TEXT_DIM)
                    Text('重试')
                      .fontSize(12.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 16, right: 16, top: 7, bottom: 7 })
                      .backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                      .borderRadius(14)
                      .onClick(() => {
                        this.loadLookbookCards(this.lbView);
                      })
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else if (this.lbCards.length === 0) {
                  Column({ space: 10 }) {
                    Text('当前分类暂无可用主题')
                      .fontSize(13)
                      .fontColor(Theme.TEXT_DIM)
                    Text('重试')
                      .fontSize(12)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 14, right: 14, top: 6, bottom: 6 })
                      .backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                      .borderRadius(13)
                      .onClick(() => {
                        this.loadLookbookCards(this.lbView);
                      })
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else {
                  Grid() {
                    ForEach(this.lbCards, (c: LookbookCardItem, idx: number) => {
                      GridItem() {
                        Stack({ alignContent: Alignment.BottomStart }) {
                          if (this.lbCardCover(c).length > 0) {
                            GalleryPhoto({ src: this.lbCardCover(c) })
                              .width('100%')
                              .height(118)
                          } else {
                            Column().width('100%').height(118).backgroundColor(Theme.CARD_HI)
                          }
                          Column()
                            .width('100%')
                            .height(118)
                            .linearGradient({
                              angle: 180,
                              colors: [['#00000000', 0.25], ['#D90B0B10', 1.0]]
                            })
                          Row({ space: 4 }) {
                            Text(c.name !== undefined ? c.name : (c.term !== undefined ? c.term : '造型'))
                              .fontSize(13.5)
                              .fontWeight(FontWeight.Bold)
                              .fontColor('#FFFFFF')
                              .maxLines(1)
                              .layoutWeight(1)
                            if (c.count !== undefined && c.count > 0) {
                              Text(`${c.count}`)
                                .fontSize(10)
                                .fontColor(Theme.ACCENT_INK)
                            }
                          }
                          .width('100%')
                          .padding({ left: 10, right: 10, bottom: 9 })
                        }
                        .width('100%')
                        .height(118)
                        .borderRadius(14)
                        .clip(true)
                        .border({ width: 0.6, color: '#24FFFFFF' })
                        .onClick(() => {
                          const tid: string = c.term !== undefined ? c.term : (c.id !== undefined ? c.id : '');
                          if (tid.length > 0) {
                            this.lbTermId = tid;
                            this.lbTermName = c.name !== undefined ? c.name : tid;
                            this.loadLookbookActors(tid, this.lbSort);
                          }
                        })
                      }
                    }, (c: LookbookCardItem, idx: number) => `lbc-${this.lbView}-${c.term || c.id || idx}`)
                  }
                  .columnsTemplate('1fr 1fr')
                  .columnsGap(10)
                  .rowsGap(10)
                  .padding({ left: 14, right: 14, bottom: 36 })
                  .layoutWeight(1)
                  .scrollBar(BarState.Off)
                }
              } else if (this.galleryMode === 'lookbook' && this.lbTermId.length > 0) {
                Row({ space: 6 }) {
                  Text(this.lbTermName)
                    .fontSize(14)
                    .fontWeight(FontWeight.Bold)
                    .fontColor(Theme.TEXT)
                    .layoutWeight(1)
                    .maxLines(1)
                  ForEach([['works', '作品最多'], ['favorite', '我常看'], ['fresh', '新面孔']], (sp: string[]) => {
                    Text(sp[1])
                      .fontSize(11)
                      .fontColor(this.lbSort === sp[0] ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                      .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                      .backgroundColor(this.lbSort === sp[0] ? Theme.ACCENT : Theme.CARD)
                      .borderRadius(10)
                      .onClick(() => {
                        if (this.lbSort !== sp[0]) {
                          this.lbSort = sp[0];
                          this.loadLookbookActors(this.lbTermId, sp[0]);
                        }
                      })
                  }, (sp: string[]) => `lbs-${sp[0]}`)
                }
                .width('100%')
                .padding({ left: 14, right: 14 })
                .alignItems(VerticalAlign.Center)

                if (this.lbActorsLoading) {
                  Column() {
                    LoadingProgress().width(26).height(26).color(Theme.ACCENT)
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else if (this.lbActorsError.length > 0) {
                  Column({ space: 10 }) {
                    Text(this.lbActorsError)
                      .fontSize(13)
                      .fontColor(Theme.TEXT_DIM)
                    Text('重试')
                      .fontSize(12.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 16, right: 16, top: 7, bottom: 7 })
                      .backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                      .borderRadius(14)
                      .onClick(() => {
                        if (this.lbTermId.length > 0) {
                          this.loadLookbookActors(this.lbTermId, this.lbSort);
                        }
                      })
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else if (this.lbActors.length === 0) {
                  Column({ space: 10 }) {
                    Text('该主题暂未匹配到人物')
                      .fontSize(13)
                      .fontColor(Theme.TEXT_DIM)
                    Text('重试')
                      .fontSize(12)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 14, right: 14, top: 6, bottom: 6 })
                      .backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                      .borderRadius(13)
                      .onClick(() => {
                        if (this.lbTermId.length > 0) {
                          this.loadLookbookActors(this.lbTermId, this.lbSort);
                        }
                      })
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else {
                  Grid() {
                    ForEach(this.lbActors, (ac: LookbookActorCard, idx: number) => {
                      GridItem() {
                        Column({ space: 6 }) {
                          Row({ space: 2 }) {
                            if (ac.covers !== undefined && ac.covers.length > 0) {
                              GalleryPhoto({ src: galleryThumb(ac.covers[0], 360) })
                                .layoutWeight(2)
                                .height(116)
                            } else {
                              Column().layoutWeight(2).height(116).backgroundColor(Theme.CARD_HI)
                            }
                            if (ac.covers !== undefined && ac.covers.length > 1) {
                              Column({ space: 2 }) {
                                GalleryPhoto({ src: galleryThumb(ac.covers[1], 240) })
                                  .width('100%')
                                  .layoutWeight(1)
                                if (ac.covers.length > 2) {
                                  GalleryPhoto({ src: galleryThumb(ac.covers[2], 240) })
                                    .width('100%')
                                    .layoutWeight(1)
                                }
                              }
                              .layoutWeight(1)
                              .height(116)
                            }
                          }
                          .width('100%')
                          .height(116)
                          .borderRadius(10)
                          .clip(true)

                          Row() {
                            Text(ac.name)
                              .fontSize(12.5)
                              .fontWeight(FontWeight.Medium)
                              .fontColor(Theme.TEXT)
                              .maxLines(1)
                              .layoutWeight(1)
                            Text(`${ac.film_count !== undefined && ac.film_count > 0 ? ac.film_count + '部' : (ac.count || 0) + '张'}`)
                              .fontSize(10.5)
                              .fontColor(Theme.ACCENT_INK)
                          }
                          .width('100%')
                          .padding({ left: 2, right: 2 })
                        }
                        .padding(6)
                        .backgroundColor(Theme.CARD)
                        .borderRadius(12)
                        .border({ width: 0.6, color: Theme.STROKE })
                        .onClick(() => {
                          const aid: number = ac.actor_id !== undefined ? ac.actor_id : (ac.id !== undefined ? ac.id : 0);
                          if (aid > 0) {
                            router.pushUrl({ url: 'ext/actors/ActorDetailPage', params: { id: aid, name: ac.name } });
                          }
                        })
                      }
                    }, (ac: LookbookActorCard, idx: number) => `lba-${ac.actor_id || ac.id || idx}-${ac.name}`)
                  }
                  .columnsTemplate('1fr 1fr')
                  .columnsGap(10)
                  .rowsGap(10)
                  .padding({ left: 14, right: 14, bottom: 36 })
                  .layoutWeight(1)
                  .scrollBar(BarState.Off)
                }
              } else {
                if (this.loading && this.channels.length === 0) {
                  Column() {
                    LoadingProgress().width(28).height(28).color(Theme.ACCENT)
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else if (this.channelsError.length > 0 && this.channels.length === 0) {
                  Column({ space: 10 }) {
                    Text(this.channelsError)
                      .fontSize(13)
                      .fontColor(Theme.TEXT_DIM)
                    Text('重试')
                      .fontSize(12.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 16, right: 16, top: 7, bottom: 7 })
                      .backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                      .borderRadius(14)
                      .onClick(() => {
                        this.loadChannels();
                      })
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else if (this.channels.length === 0) {
                  Column({ space: 10 }) {
                    Text('暂无可用视觉频道')
                      .fontSize(13)
                      .fontColor(Theme.TEXT_DIM)
                    Text('重试')
                      .fontSize(12)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                      .padding({ left: 14, right: 14, top: 6, bottom: 6 })
                      .backgroundColor(Theme.accentAlpha(0.18))
                      .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                      .borderRadius(13)
                      .onClick(() => {
                        this.loadChannels();
                      })
                  }
                  .width('100%')
                  .layoutWeight(1)
                  .justifyContent(FlexAlign.Center)
                } else {
                  Grid() {
                    ForEach(this.channels, (ch: VisualChannelItem, idx: number) => {
                      GridItem() {
                        GalleryCrossfadeCard({
                          title: ch.name,
                          source: ch.source !== undefined ? ch.source : (ch.is_builtin ? 'curated' : 'custom'),
                          covers: ch.covers !== undefined ? ch.covers : [],
                          fallbackCover: ch.cover,
                          tick: this.galleryTick,
                          stagger: idx,
                          onTap: () => { this.openChannel(ch); }
                        })
                      }
                    }, (ch: VisualChannelItem) => `vc-${ch.id}`)
                  }
                  .columnsTemplate('1fr 1fr')
                  .columnsGap(10)
                  .rowsGap(10)
                  .padding({ left: 14, right: 14, bottom: 36 })
                  .layoutWeight(1)
                  .scrollBar(BarState.Off)
                }
              }
            }
            .width('100%')
            .layoutWeight(1)
        } else {
          if (this.stillsLoading) {
            Column() {
              LoadingProgress().width(28).height(28).color(Theme.ACCENT)
            }
            .width('100%')
            .layoutWeight(1)
            .justifyContent(FlexAlign.Center)
          } else if (this.stillsError.length > 0) {
            Column({ space: 10 }) {
              Text(this.stillsError)
                .fontSize(13)
                .fontColor(Theme.TEXT_DIM)
              Text('重试')
                .fontSize(12.5)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ACCENT_INK)
                .padding({ left: 16, right: 16, top: 7, bottom: 7 })
                .backgroundColor(Theme.accentAlpha(0.18))
                .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                .borderRadius(14)
                .onClick(() => {
                  if (this.similarMode) {
                    this.findSimilarByRef(this.lastSimilarKey, this.lastSimilarUrl, this.lastSimilarMid, this.lastSimilarLabel);
                  } else if (this.activeChannel !== undefined) {
                    this.openChannel(this.activeChannel, this.lastChannelShuffle);
                  }
                })
            }
            .width('100%')
            .layoutWeight(1)
            .justifyContent(FlexAlign.Center)
          } else if (this.stills.length === 0) {
            Column({ space: 8 }) {
              Text(this.similarMode ? '暂未检索到相似画面' : '该频道暂未匹配到高纯净度剧照')
                .fontSize(13)
                .fontColor(Theme.TEXT_DIM)
              if (!this.similarMode) {
                Text('可在右上角「管理」中新增或调整画廊主题')
                  .fontSize(11)
                  .fontColor(Theme.TEXT_FAINT)
              }
              Text('重试')
                .fontSize(12)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ACCENT_INK)
                .padding({ left: 14, right: 14, top: 6, bottom: 6 })
                .backgroundColor(Theme.accentAlpha(0.18))
                .border({ width: 0.6, color: Theme.inkAlpha(0.38) })
                .borderRadius(13)
                .onClick(() => {
                  if (this.similarMode) {
                    this.findSimilarByRef(this.lastSimilarKey, this.lastSimilarUrl, this.lastSimilarMid, this.lastSimilarLabel);
                  } else if (this.activeChannel !== undefined) {
                    this.openChannel(this.activeChannel, this.lastChannelShuffle);
                  }
                })
            }
            .width('100%')
            .layoutWeight(1)
            .justifyContent(FlexAlign.Center)
          } else {
            // 直接沿用抽卡墙（GachaWall）同款原生 WaterFlow 真比例瀑布流，画面零文字遮挡，轻点放大 / 长按找类似
            WaterFlow() {
              ForEach(this.stills, (st: ChannelStillItem, sIdx: number) => {
                FlowItem() {
                  GalleryStillTile({
                    still: st,
                    ratio: this.stillRatioOf(st),
                    onImgSize: (w: number, h: number) => {
                      this.queueRatioUpdate(st.still_key, w / h);
                    },
                    onZoom: () => {
                      this.openStillViewer(sIdx);
                    },
                    onFindSimilar: () => {
                      this.findSimilar(st);
                    },
                    onOpenFilm: () => {
                      const dp: DetailParams = { id: st.metadata_id };
                      router.pushUrl({ url: 'pages/DetailPage', params: dp });
                    }
                  })
                }
                .width('100%')
              }, (st: ChannelStillItem, sIdx: number) => `vst-${st.still_key}-${sIdx}`)
            }
            .columnsTemplate(this.wfColsTemplate())
            .columnsGap(8)
            .rowsGap(8)
            .cachedCount(10)
            .padding({ left: 10, right: 10, bottom: 36 })
            .layoutWeight(1)
            .scrollBar(BarState.Off)
            .gesture(
              PinchGesture({ fingers: 2 }).onActionEnd((ev: GestureEvent) => {
                Personalize.zoomStills(ev.scale);
              })
            )
          }
        }
      }
      .width('100%')
      .height('100%')

      // 新建 / 编辑频道弹层
      if (this.showEdit) {
        Column() {
          Column({ space: 10 }) {
            Row() {
              Text(this.editId > 0 ? '编辑视觉频道' : '新建视觉频道')
                .fontSize(15)
                .fontWeight(FontWeight.Bold)
                .fontColor('#FFFFFF')
              Blank()
              SymbolGlyph($r('sys.symbol.xmark'))
                .fontSize(14)
                .fontColor(['#B3FFFFFF'])
                .onClick(() => { this.showEdit = false; })
            }.width('100%')

            TextInput({ text: this.editName, placeholder: '频道名（如：白袜与阳光）' })
              .fontSize(13)
              .fontColor(Theme.TEXT)
              .backgroundColor(Theme.BG_RAISED)
              .borderRadius(10)
              .onChange((v: string) => { this.editName = v; })

            TextInput({ text: this.editPrompt, placeholder: '关键词 / 画面描述（空格分隔，如：白袜 校园 阳光）' })
              .fontSize(12.5)
              .fontColor(Theme.TEXT)
              .backgroundColor(Theme.BG_RAISED)
              .borderRadius(10)
              .onChange((v: string) => { this.editPrompt = v; })

            Row({ space: 10 }) {
              Text('取消')
                .fontSize(13)
                .fontColor(Theme.TEXT_DIM)
                .layoutWeight(1)
                .textAlign(TextAlign.Center)
                .padding({ top: 10, bottom: 10 })
                .backgroundColor('#1EFFFFFF')
                .borderRadius(12)
                .onClick(() => { this.showEdit = false; })
              Text('保存')
                .fontSize(13)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ON_ACCENT)
                .layoutWeight(1)
                .textAlign(TextAlign.Center)
                .padding({ top: 10, bottom: 10 })
                .backgroundColor(Theme.ACCENT)
                .borderRadius(12)
                .onClick(() => { this.saveChannel(); })
            }.width('100%')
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
        .onClick(() => { this.showEdit = false; })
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
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
