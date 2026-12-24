import { display } from '@kit.ArkUI';
import { BusinessError } from '@kit.BasicServicesKit';
import { MediaItem } from '../common/Types';
import { Store, AccountSession } from '../common/Store';
import { httpPost } from '../common/Http';
import { Theme } from '../common/Theme';
import { TonightButton } from './Tonight';
import { runtimeText } from '../common/Util';
import { MarkBadges } from './MarkBadges';
import { GlowOrb, ParticleField } from './Fx';
import { ArtColor } from '../common/ArtColor';
import { Motion } from '../common/Motion';

interface WidePreviewReply {
  ok?: boolean;
  busy?: boolean;
  url?: string;
}

const PREF_HERO_STATIC: string = 'hero_live_static';
const PREF_REDUCE_MOTION: string = 'reduce_motion';
const WIDE_BREAKPOINT: number = 720;
const INTERVAL_STATIC_MS: number = 7000;
const INTERVAL_LIVE_MS: number = 10500;
const PHONE_INFO_H: number = 188;

// 每次进入动态展示时重新等首帧，避免慢连接下先盖住静态底图。
@Component
struct HeroLiveFrame {
  @Prop src: string = '';
  @State private readySrc: string = '';
  onFailure: (url: string) => void = () => {};

  build() {
    Image(this.src)
      .width('100%')
      .height('100%')
      .objectFit(ImageFit.Contain)
      .backgroundColor(this.readySrc === this.src ? Theme.CARD_HI : Color.Transparent)
      .onComplete((ev) => {
        if (ev !== undefined && ev.loadingStatus === 1 && ev.width > 0) {
          this.readySrc = this.src;
        }
      })
      .onError(() => {
        this.readySrc = '';
        this.onFailure(this.src);
      })
  }
}

/**
 * 首页顶部 Hero 轮播：
 * - 手机端（<720vp）：上方完整不压暗 16:9 核心媒体区，下方固定左侧小竖海报 + 右侧资料与操作按钮；
 * - 宽屏（>=720vp）：左资料区、右 16:9 核心媒体区；
 * - 仅当前可见单张播放服务端已签名的 8 秒单播 `live_cover_wide`（走既有 Store.I.img），
 *   动图请求/播放期间始终保留静态底图与小竖海报，离屏、手动静态或减少动效时立即停播并回退静态；
 * - 取色光晕与微光仅落在资料区，不遮盖或压暗 16:9 画面。
 */
@Component
export struct HeroBanner {
  /**
   * 2.6.1.32：必须是 `@Prop` —— 父组件 `this.home` 换了新数据后子组件才会跟着刷新。
   */
  @Prop @Watch('onItemsChanged') items: MediaItem[] = [];
  /** 是否在视口内可见；离屏时停止动图与自动轮播。 */
  @Prop @Watch('schedulePreview') active: boolean = true;
  onPlay: (item: MediaItem) => void = () => {};
  onDetail: (item: MediaItem) => void = () => {};
  onIndexChange: (index: number) => void = () => {};

  @State current: number = 0;
  @StorageProp('amaneFx') @Watch('schedulePreview') fx: number = 2;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('amaneReduceMotion') @Watch('schedulePreview') reduceMotion: boolean = false;
  /** 当前这张横幅的主色（一片一色，仅用于资料区光晕与番号底色）。 */
  @State tint: string = '';
  @State alpha: number = 0;
  @State private containerW: number = 390;
  @State private preferStatic: boolean = false;
  @State private prefReduceMotion: boolean = false;
  @State private mounted: boolean = true;
  @State private failedFanart: Record<number, boolean> = {};
  @State private failedPoster: Record<number, boolean> = {};
  @State private failedLiveUrl: Record<number, string> = {};

  @State private wideUrls: Record<number, string> = {};
  private previewDelay: number = -1;
  private previewTried: Set<number> = new Set<number>();
  private previewEpoch: number = 0;
  private previewSession: AccountSession | undefined = undefined;
  private swiperCtrl: SwiperController = new SwiperController();
  private tintFor: number = -1;
  private firstId: number = -1;

  aboutToAppear(): void {
    this.mounted = true;
    this.containerW = this.initialWidth();
    this.preferStatic = Store.I.prefString(PREF_HERO_STATIC, '0') === '1';
    this.prefReduceMotion = Store.I.prefString(PREF_REDUCE_MOTION, '0') === '1';
    this.firstId = this.items.length > 0 ? this.items[0].id : -1;
    this.loadTint(0);
    this.notifyIndex(this.current);
    if (this.isReducedMotion()) {
      this.alpha = 1;
    } else {
      animateTo({ duration: 260, curve: Curve.EaseOut }, () => {
        this.alpha = 1;
      });
    }
  }

  aboutToDisappear(): void {
    this.mounted = false;
    this.cancelPreview();
    this.previewEpoch++;
  }

  private cancelPreview(): void {
    if (this.previewDelay >= 0) {
      clearTimeout(this.previewDelay);
      this.previewDelay = -1;
    }
  }

  private schedulePreview(): void {
    this.cancelPreview();
    if (this.previewSession === undefined || !Store.I.isSessionCurrent(this.previewSession)) {
      this.previewSession = Store.I.captureSession();
      this.previewEpoch++;
      this.previewTried.clear();
      this.wideUrls = {};
    }
    if (!this.mounted || !this.active || this.preferStatic || this.isReducedMotion() ||
      Store.I.token.length === 0) {
      return;
    }
    const item = this.currentItem();
    if (item === undefined || item.id <= 0 || this.rawLiveWide(item).length > 0 ||
      this.previewTried.has(item.id)) {
      return;
    }
    const id: number = item.id;
    const bound: AccountSession = Store.I.captureSession();
    const epoch = this.previewEpoch;
    this.previewDelay = setTimeout(() => {
      this.previewDelay = -1;
      const showing = this.currentItem();
      if (!this.mounted || !this.active || this.preferStatic || this.isReducedMotion() ||
        showing === undefined || showing.id !== id || !Store.I.isSessionCurrent(bound)) {
        return;
      }
      this.previewTried.add(id);
      this.preparePreview(id, bound, epoch);
    }, 600);
  }

  private async preparePreview(id: number, bound: AccountSession, epoch: number): Promise<void> {
    try {
      const raw: string = await httpPost(`${Store.I.user}/api/user/items/${id}/live-cover/ensure`,
        Store.I.token, '{"variant":"wide","once":true}', 35000);
      if (!this.mounted || epoch !== this.previewEpoch || !Store.I.isSessionCurrent(bound) ||
        !this.items.some((film: MediaItem) => film.id === id)) {
        return;
      }
      const reply: WidePreviewReply = JSON.parse(raw) as WidePreviewReply;
      if (reply.ok && typeof reply.url === 'string' && reply.url.startsWith('/api/')) {
        const next: Record<number, string> = {};
        this.items.forEach((film: MediaItem) => {
          if (this.wideUrls[film.id]) next[film.id] = this.wideUrls[film.id];
        });
        next[id] = reply.url;
        this.wideUrls = next;
      } else if (reply.busy) {
        this.previewTried.delete(id);
      }
    } catch (_err) {
      if (this.mounted && epoch === this.previewEpoch && Store.I.isSessionCurrent(bound)) {
        this.previewTried.delete(id);
      }
    }
  }

  private initialWidth(): number {
    try {
      const d: display.Display = display.getDefaultDisplaySync();
      const vpW: number = px2vp(d.width);
      return vpW > 0 ? vpW : 390;
    } catch (_err) {
      return 390;
    }
  }

  private isReducedMotion(): boolean {
    const lowFx: boolean = this.fx <= 0;
    const sysReduced: boolean = this.reduceMotion;
    const prefReduced: boolean = this.prefReduceMotion;
    return lowFx || sysReduced || prefReduced;
  }

  private isWide(): boolean {
    return this.containerW >= WIDE_BREAKPOINT;
  }

  private cardWidth(): number {
    const w: number = this.containerW - Theme.PAGE_PAD * 2;
    return w > 240 ? w : 240;
  }

  private phoneMediaH(): number {
    return Math.round(this.cardWidth() * 9 / 16);
  }

  private wideMediaW(): number {
    const w: number = Math.round(this.cardWidth() * 0.58);
    return w > 640 ? 640 : w;
  }

  private wideMediaH(): number {
    return Math.round(this.wideMediaW() * 9 / 16);
  }

  private wideInfoW(): number {
    const w: number = this.cardWidth() - this.wideMediaW();
    return w > 0 ? w : 0;
  }

  private slideHeight(): number {
    if (this.isWide()) {
      return this.wideMediaH();
    }
    return this.phoneMediaH() + PHONE_INFO_H;
  }

  private posterW(): number {
    if (this.isWide()) {
      return this.containerW >= 900 ? 86 : 72;
    }
    return 80;
  }

  private posterH(): number {
    if (this.isWide()) {
      return this.containerW >= 900 ? 129 : 108;
    }
    return 120;
  }

  private rawLiveWide(item: MediaItem): string {
    const raw: string | undefined = item.live_cover_wide;
    if (raw === undefined || raw === null || raw.trim().length === 0) {
      return this.wideUrls[item.id] || '';
    }
    return raw.trim();
  }

  private liveCoverSrc(item: MediaItem): string {
    const raw: string = this.rawLiveWide(item);
    if (raw.length === 0) {
      return '';
    }
    return Store.I.img(raw);
  }

  private staticStageSrc(item: MediaItem): string {
    const usePoster: boolean = this.failedFanart[item.id] === true || item.fanart.length === 0;
    const raw: string = usePoster ? (item.poster.length > 0 ? item.poster : item.fanart) : item.fanart;
    return raw.length > 0 ? Store.I.img(raw) : '';
  }

  private posterThumbSrc(item: MediaItem): string {
    const useFanart: boolean = this.failedPoster[item.id] === true || item.poster.length === 0;
    const raw: string = useFanart ? (item.fanart.length > 0 ? item.fanart : item.poster) : item.poster;
    return raw.length > 0 ? Store.I.img(raw) : '';
  }

  private isLiveFailed(item: MediaItem): boolean {
    const liveUrl: string = this.liveCoverSrc(item);
    return liveUrl.length > 0 && this.failedLiveUrl[item.id] === liveUrl;
  }

  private hasLiveCandidate(item: MediaItem): boolean {
    return this.rawLiveWide(item).length > 0 && !this.isReducedMotion();
  }

  private canShowLive(item: MediaItem, index: number): boolean {
    const isMounted: boolean = this.mounted;
    const isActive: boolean = this.active;
    const curIdx: number = this.current;
    const isStatic: boolean = this.preferStatic;
    const reduced: boolean = this.isReducedMotion();
    const failedUrl: string | undefined = this.failedLiveUrl[item.id];
    if (!isMounted || !isActive || index !== curIdx || isStatic || reduced) {
      return false;
    }
    const liveUrl: string = this.liveCoverSrc(item);
    if (liveUrl.length === 0) {
      return false;
    }
    return failedUrl !== liveUrl;
  }

  private currentItem(): MediaItem | undefined {
    if (this.items.length === 0) {
      return undefined;
    }
    const idx: number = this.current >= 0 && this.current < this.items.length ? this.current : 0;
    return this.items[idx];
  }

  private swiperInterval(): number {
    const cur: MediaItem | undefined = this.currentItem();
    if (cur !== undefined && this.canShowLive(cur, this.current)) {
      return INTERVAL_LIVE_MS;
    }
    return INTERVAL_STATIC_MS;
  }

  private markFanartFailed(item: MediaItem): void {
    if (item.fanart.length === 0 || item.poster.length === 0 || this.failedFanart[item.id] === true) {
      return;
    }
    const next: Record<number, boolean> = {};
    const keys: string[] = Object.keys(this.failedFanart);
    for (let i = 0; i < keys.length; i++) {
      const k: number = Number(keys[i]);
      if (this.failedFanart[k]) {
        next[k] = true;
      }
    }
    next[item.id] = true;
    this.failedFanart = next;
  }

  private markPosterFailed(item: MediaItem): void {
    if (item.poster.length === 0 || item.fanart.length === 0 || this.failedPoster[item.id] === true) {
      return;
    }
    const next: Record<number, boolean> = {};
    const keys: string[] = Object.keys(this.failedPoster);
    for (let i = 0; i < keys.length; i++) {
      const k: number = Number(keys[i]);
      if (this.failedPoster[k]) {
        next[k] = true;
      }
    }
    next[item.id] = true;
    this.failedPoster = next;
  }

  private markLiveFailed(item: MediaItem, liveUrl: string): void {
    if (liveUrl.length === 0 || this.failedLiveUrl[item.id] === liveUrl) {
      return;
    }
    const next: Record<number, string> = {};
    const keys: string[] = Object.keys(this.failedLiveUrl);
    for (let i = 0; i < keys.length; i++) {
      const k: number = Number(keys[i]);
      const v: string = this.failedLiveUrl[k];
      if (v !== undefined && v.length > 0) {
        next[k] = v;
      }
    }
    next[item.id] = liveUrl;
    this.failedLiveUrl = next;
  }

  private clearLiveFailed(itemId: number): void {
    if (this.failedLiveUrl[itemId] === undefined) {
      return;
    }
    const next: Record<number, string> = {};
    const keys: string[] = Object.keys(this.failedLiveUrl);
    for (let i = 0; i < keys.length; i++) {
      const k: number = Number(keys[i]);
      if (k === itemId) {
        continue;
      }
      const v: string = this.failedLiveUrl[k];
      if (v !== undefined && v.length > 0) {
        next[k] = v;
      }
    }
    this.failedLiveUrl = next;
  }

  private toggleStaticMode(item: MediaItem): void {
    if (this.preferStatic) {
      this.preferStatic = false;
      Store.I.prefSetString(PREF_HERO_STATIC, '0');
      this.clearLiveFailed(item.id);
    } else if (this.isLiveFailed(item)) {
      this.clearLiveFailed(item.id);
    } else {
      this.preferStatic = true;
      Store.I.prefSetString(PREF_HERO_STATIC, '1');
    }
    this.schedulePreview();
  }

  private notifyIndex(index: number): void {
    this.schedulePreview();
    if (this.items.length === 0) {
      return;
    }
    const safeIdx: number = index >= 0 && index < this.items.length ? index : 0;
    this.onIndexChange(safeIdx);
  }

  private onItemsChanged(): void {
    const nowId: number = this.items.length > 0 ? this.items[0].id : -1;
    const batchChanged: boolean = this.firstId !== -1 && nowId !== this.firstId;
    if (batchChanged) {
      this.previewTried.clear();
    }
    if (this.current >= this.items.length || batchChanged) {
      this.current = 0;
      this.swiperCtrl.changeIndex(0, false);
    }
    this.notifyIndex(this.current);
    if (this.firstId !== -1 && nowId === this.firstId) {
      return;
    }
    this.tintFor = -1;
    this.loadTint(this.current);
    if (batchChanged && !this.isReducedMotion()) {
      this.swapFade();
    }
    this.firstId = nowId;
  }

  /** 换图时先压到 0.25 再淡回 1（约 260ms），避免"突然变成另一张"。 */
  private swapFade(): void {
    this.alpha = 0.25;
    animateTo({ duration: 260, curve: Curve.EaseOut }, () => {
      this.alpha = 1;
    });
  }

  private loadTint(index: number): void {
    if (index < 0 || index >= this.items.length || this.tintFor === index) {
      return;
    }
    this.tintFor = index;
    const item: MediaItem = this.items[index];
    const raw: string = item.fanart.length > 0 ? item.fanart : item.poster;
    if (raw.length === 0) {
      this.tint = '';
      return;
    }
    const url: string = Store.I.img(raw);
    const cached: string = ArtColor.cached(url);
    if (cached.length > 0) {
      this.tint = cached;
      return;
    }
    this.tint = '';
    ArtColor.of(url, Store.I.token).then((accent: string) => {
      if (accent.length > 0 && this.tintFor === index) {
        this.tint = accent;
      }
    }).catch((err: BusinessError) => {
      console.info(`[amane] hero tint: ${err.code}`);
    });
  }

  private glowColor(): string {
    return this.tint.length > 0 ? this.tint : Theme.ACCENT;
  }

  private metaLine(item: MediaItem): string {
    const rt: string = runtimeText(item.runtime);
    if (rt.length > 0 && item.studio.length > 0) {
      return `${rt} · ${item.studio}`;
    }
    if (rt.length > 0) {
      return rt;
    }
    return item.studio;
  }

  private markTouchBusy(ev: TouchEvent): void {
    if (ev.type === TouchType.Down || ev.type === TouchType.Move) {
      AppStorage.setOrCreate<number>('rowTouchAt', Date.now());
    }
  }

  private infoBorder(): BorderOptions {
    if (this.isWide()) {
      const leftEdge: EdgeWidths = { left: 0.5 };
      const opt: BorderOptions = { width: leftEdge, color: Theme.alphaOf(Theme.TEXT, 0.10) };
      return opt;
    }
    const topEdge: EdgeWidths = { top: 0.5 };
    const opt: BorderOptions = { width: topEdge, color: Theme.alphaOf(Theme.TEXT, 0.10) };
    return opt;
  }

  private dotAnim(): AnimateParam {
    if (this.isReducedMotion()) {
      const opt: AnimateParam = { duration: 0 };
      return opt;
    }
    const opt: AnimateParam = { curve: Motion.springTap() };
    return opt;
  }

  @Builder
  MediaStage(item: MediaItem, index: number) {
    Stack({ alignContent: Alignment.Center }) {
      Column()
        .width('100%')
        .height('100%')
        .backgroundColor(Theme.CARD_HI)

      if (this.staticStageSrc(item).length > 0) {
        Image(this.staticStageSrc(item))
          .width('100%')
          .height('100%')
          .objectFit(ImageFit.Cover)
          .onError(() => {
            this.markFanartFailed(item);
          })
      } else {
        Text(item.number.length > 0 ? item.number : item.title)
          .fontSize(14)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT_FAINT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .padding({ left: 16, right: 16 })
      }

      if (this.canShowLive(item, index)) {
        HeroLiveFrame({
          src: this.liveCoverSrc(item),
          onFailure: (url: string) => this.markLiveFailed(item, url)
        })
      }

      // 影院边缘柔化过渡：消去与信息区之间的生硬直角切线
      Column()
        .width('100%')
        .height('100%')
        .linearGradient(this.isWide()
          ? { angle: 90, colors: [['#CC0B0A10', 0.0], ['#330B0A10', 0.16], ['#000B0A10', 0.34]] }
          : { angle: 180, colors: [['#000B0A10', 0.56], ['#880B0A10', 0.84], ['#E60B0A10', 1.0]] })
        .hitTestBehavior(HitTestMode.None)
    }
    .width(this.isWide() ? this.wideMediaW() : '100%')
    .height(this.isWide() ? this.wideMediaH() : this.phoneMediaH())
    .clip(true)
    .onTouch((ev: TouchEvent) => {
      this.markTouchBusy(ev);
    })
  }

  @Builder
  TopMetaBar(item: MediaItem, index: number) {
    Row({ space: 8 }) {
      Row({ space: 5 }) {
        SymbolGlyph($r('sys.symbol.wand_and_stars'))
          .fontSize(10)
          .fontColor([Theme.GOLD])
        Text('翻牌子')
          .fontSize(10)
          .fontColor(Theme.GOLD)
          .fontWeight(FontWeight.Medium)
        Text('|')
          .fontSize(9)
          .fontColor(Theme.alphaOf(Theme.TEXT, 0.30))
        Text('下拉换一批')
          .fontSize(9)
          .fontColor(Theme.TEXT_DIM)
      }
      .padding({ left: 9, right: 9, top: 4, bottom: 4 })
      .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
      .backgroundColor(Theme.alphaOf(Theme.BG, 0.48))
      .border({ width: 0.5, color: Theme.alphaOf(Theme.TEXT, 0.18) })
      .borderRadius(11)

      Blank()

      if (this.hasLiveCandidate(item)) {
        Row({ space: 5 }) {
          Column()
            .width(5)
            .height(5)
            .borderRadius(3)
            .backgroundColor(this.canShowLive(item, index) ? Theme.ACCENT_INK : Theme.TEXT_FAINT)
          Text(this.preferStatic || this.isLiveFailed(item) ? '静态' : '动图')
            .fontSize(10)
            .fontWeight(FontWeight.Medium)
            .fontColor(this.canShowLive(item, index) ? Theme.TEXT : Theme.TEXT_DIM)
        }
        .padding({ left: 8, right: 9, top: 4, bottom: 4 })
        .backgroundColor(this.canShowLive(item, index)
          ? Theme.alphaOf(this.glowColor(), 0.24)
          : Theme.alphaOf(Theme.BG, 0.42))
        .border({
          width: 0.5,
          color: this.canShowLive(item, index)
            ? Theme.alphaOf(this.glowColor(), 0.48)
            : Theme.alphaOf(Theme.TEXT, 0.18)
        })
        .borderRadius(11)
        .onClick(() => {
          this.toggleStaticMode(item);
        })
      }
    }
    .width('100%')
    .alignItems(VerticalAlign.Center)
  }

  @Builder
  PosterThumb(item: MediaItem) {
    Stack({ alignContent: Alignment.Center }) {
      if (this.posterThumbSrc(item).length > 0) {
        Image(this.posterThumbSrc(item))
          .width('100%')
          .height('100%')
          .objectFit(ImageFit.Cover)
          .onError(() => {
            this.markPosterFailed(item);
          })
      } else {
        Text(item.number)
          .fontSize(10)
          .fontColor(Theme.TEXT_FAINT)
          .maxLines(2)
          .textAlign(TextAlign.Center)
          .padding(4)
      }
    }
    .width(this.posterW())
    .height(this.posterH())
    .borderRadius(8)
    .clip(true)
    .backgroundColor(Theme.CARD_HI)
    .border({ width: 0.65, color: Theme.alphaOf(Theme.TEXT, 0.18) })
    .shadow({ radius: 12, color: Theme.alphaOf(Theme.BG, 0.52), offsetX: 0, offsetY: 4 })
  }

  @Builder
  ActionButtons(item: MediaItem) {
    Row({ space: 8 }) {
      Button() {
        Row({ space: 5 }) {
          SymbolGlyph($r('sys.symbol.play_fill'))
            .fontSize(12)
            .fontColor([Theme.ON_ACCENT])
          Text(item.position > 0 ? '继续播放' : '立即播放')
            .fontSize(13)
            .fontColor(Theme.ON_ACCENT)
            .fontWeight(FontWeight.Medium)
        }
      }
      .height(this.isWide() ? 36 : 34)
      .padding({ left: 14, right: 15 })
      .backgroundColor(Color.Transparent)
      .linearGradient(Theme.ctaGradient())
      .border({ width: 0.75, color: Theme.alphaOf(Theme.TEXT, 0.22) })
      .borderRadius(Theme.R_PILL)
      .shadow({ radius: 16, color: Theme.alphaOf(Theme.ACCENT, 0.36), offsetX: 0, offsetY: 5 })
      .onClick(() => {
        this.onPlay(item);
      })

      Button('详情')
        .height(this.isWide() ? 36 : 34)
        .padding({ left: 14, right: 14 })
        .fontSize(13)
        .fontWeight(FontWeight.Medium)
        .fontColor(Theme.TEXT)
        .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
        .backgroundColor(Theme.alphaOf(Theme.TEXT, 0.14))
        .borderRadius(Theme.R_PILL)
        .border({ width: 0.75, color: Theme.alphaOf(Theme.TEXT, 0.24) })
        .onClick(() => {
          this.onDetail(item);
        })
      TonightButton({ itemId: item.id, compact: true })
    }
    .alignItems(VerticalAlign.Center)
  }

  @Builder
  InfoAmbient() {
    if (this.fx >= 1) {
      Stack({ alignContent: Alignment.BottomStart }) {
        GlowOrb({
          color: this.glowColor(),
          diameter: this.fx >= 2 ? 280 : 220,
          alpha: this.fx >= 2 ? 0.38 : 0.24,
          breath: true,
          period: 3400
        })
          .translate({ x: -72, y: 78 })
      }
      .width('100%')
      .height('100%')
      .hitTestBehavior(HitTestMode.None)

      if (this.fx >= 2) {
        Stack({ alignContent: Alignment.TopEnd }) {
          GlowOrb({
            color: ArtColor.second(this.glowColor()),
            diameter: 200,
            alpha: 0.16,
            breath: true,
            period: 4600
          })
            .translate({ x: 56, y: -64 })
        }
        .width('100%')
        .height('100%')
        .hitTestBehavior(HitTestMode.None)

        ParticleField({ count: 12, color: Theme.TEXT, alpha: 0.26, drift: 1 })
      }
    }
  }

  @Builder
  InfoPanel(item: MediaItem, index: number) {
    Stack({ alignContent: Alignment.TopStart }) {
      this.InfoAmbient()

      if (this.isWide()) {
        Column() {
          this.TopMetaBar(item, index)

          Row({ space: 12 }) {
            this.PosterThumb(item)

            Column({ space: 5 }) {
              Text(item.title.length > 0 ? item.title : item.number)
                .fontSize(this.containerW >= 900 ? 18 : 16)
                .fontWeight(FontWeight.Bold)
                .fontColor(Theme.TEXT)
                .lineHeight(this.containerW >= 900 ? 24 : 21)
                .maxLines(2)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .width('100%')

              Row({ space: 6 }) {
                if (item.number.length > 0) {
                  Text(item.number)
                    .fontSize(10.5)
                    .fontColor(Theme.TEXT)
                    .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                    .backgroundColor(Theme.alphaOf(this.glowColor(), 0.30))
                    .borderRadius(4)
                }
                if (item.marks !== undefined && item.marks !== null && item.marks.length > 0) {
                  MarkBadges({ marks: item.marks, max: 3, badgeSize: 9, fill: 'dark' })
                }
              }
              .width('100%')
              .alignItems(VerticalAlign.Center)

              if (this.metaLine(item).length > 0) {
                Text(this.metaLine(item))
                  .fontSize(11)
                  .fontColor(Theme.TEXT_FAINT)
                  .maxLines(1)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                  .width('100%')
              }
            }
            .layoutWeight(1)
            .alignItems(HorizontalAlign.Start)
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)

          this.ActionButtons(item)
        }
        .width('100%')
        .height('100%')
        .padding({ left: 16, right: 16, top: 12, bottom: 12 })
        .alignItems(HorizontalAlign.Start)
        .justifyContent(FlexAlign.SpaceBetween)
      } else {
        Column({ space: 10 }) {
          this.TopMetaBar(item, index)

          Row({ space: 12 }) {
            this.PosterThumb(item)

            Column() {
              Column({ space: 5 }) {
                Text(item.title.length > 0 ? item.title : item.number)
                  .fontSize(15.5)
                  .fontWeight(FontWeight.Bold)
                  .fontColor(Theme.TEXT)
                  .lineHeight(20)
                  .maxLines(2)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                  .width('100%')

                Row({ space: 5 }) {
                  if (item.number.length > 0) {
                    Text(item.number)
                      .fontSize(10.5)
                      .fontColor(Theme.TEXT)
                      .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                      .backgroundColor(Theme.alphaOf(this.glowColor(), 0.30))
                      .borderRadius(4)
                  }
                  if (item.marks !== undefined && item.marks !== null && item.marks.length > 0) {
                    MarkBadges({ marks: item.marks, max: 3, badgeSize: 9, fill: 'dark' })
                  }
                }
                .width('100%')
                .alignItems(VerticalAlign.Center)

                if (this.metaLine(item).length > 0) {
                  Text(this.metaLine(item))
                    .fontSize(11)
                    .fontColor(Theme.TEXT_FAINT)
                    .maxLines(1)
                    .textOverflow({ overflow: TextOverflow.Ellipsis })
                    .width('100%')
                }
              }
              .width('100%')
              .alignItems(HorizontalAlign.Start)

              this.ActionButtons(item)
            }
            .layoutWeight(1)
            .height(128)
            .alignItems(HorizontalAlign.Start)
            .justifyContent(FlexAlign.SpaceBetween)
          }
          .width('100%')
          .alignItems(VerticalAlign.Top)
        }
        .width('100%')
        .height('100%')
        .padding({ left: 12, right: 12, top: 10, bottom: 12 })
        .alignItems(HorizontalAlign.Start)
      }
    }
    .width(this.isWide() ? this.wideInfoW() : '100%')
    .height(this.isWide() ? this.wideMediaH() : PHONE_INFO_H)
    .backgroundColor(Color.Transparent)
    .linearGradient({
      angle: 180,
      colors: [['#D60B0A10', 0.0], ['#EB0B0A10', 1.0]]
    })
    .clip(true)
    .border(this.infoBorder())
    .onTouch((ev: TouchEvent) => {
      this.markTouchBusy(ev);
    })
  }

  build() {
    Column({ space: 10 }) {
      if (this.items.length > 0) {
        Swiper(this.swiperCtrl) {
          ForEach(this.items, (item: MediaItem, index: number) => {
            Column() {
              Stack({ alignContent: Alignment.TopStart }) {
                // 全幅环境色光柔焦铺底：彻底消去纯色死空白块，保持前景图比例不被粗暴裁切
                if (this.staticStageSrc(item).length > 0) {
                  Image(this.staticStageSrc(item))
                    .width('100%')
                    .height('100%')
                    .objectFit(ImageFit.Cover)
                    .blur(46)
                    .opacity(0.45)
                }

                if (this.isWide()) {
                  Row() {
                    this.InfoPanel(item, index)
                    this.MediaStage(item, index)
                  }
                  .width('100%')
                  .height(this.wideMediaH())
                } else {
                  Column() {
                    this.MediaStage(item, index)
                    this.InfoPanel(item, index)
                  }
                  .width('100%')
                  .height(this.slideHeight())
                }
              }
              .width('100%')
              .height(this.isWide() ? this.wideMediaH() : this.slideHeight())
              .borderRadius(Theme.R_CARD)
              .clip(true)
              .backgroundColor('#0B0A10')
              .border({ width: 0.75, color: Theme.alphaOf(Theme.TEXT, 0.14) })
              .shadow({ radius: 22, color: Theme.alphaOf(Theme.BG, 0.55), offsetX: 0, offsetY: 8 })
            }
            .width('100%')
            .height(this.slideHeight())
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
            .onClick(() => {
              this.onDetail(item);
            })
          }, (item: MediaItem, index: number) => `${item.id}-${index}-${this.rawLiveWide(item)}`)
        }
        .autoPlay(this.items.length > 1 && this.active && !this.isReducedMotion())
        .interval(this.swiperInterval())
        .loop(true)
        .indicator(false)
        .width('100%')
        .height(this.slideHeight())
        .onChange((index: number) => {
          this.current = index;
          this.loadTint(index);
          this.notifyIndex(index);
        })

        if (this.items.length > 1) {
          Row({ space: 5 }) {
            ForEach(this.items, (it: MediaItem, index: number) => {
              Column()
                .width(index === this.current ? 18 : 5)
                .height(4)
                .borderRadius(2)
                .backgroundColor(index === this.current
                  ? Theme.alphaOf(Theme.TEXT, 0.92)
                  : Theme.alphaOf(Theme.TEXT, 0.28))
                .animation(this.dotAnim())
            }, (it: MediaItem, index: number) => `dot-${it.id}-${index}-${index === this.current ? 1 : 0}`)
          }
          .width('100%')
          .height(10)
          .justifyContent(FlexAlign.Center)
          .alignItems(VerticalAlign.Center)
        }
      }
    }
    .width('100%')
    .padding({ top: this.topInset + 62, bottom: 12 })
    .backgroundColor(Theme.BG)
    .opacity(this.alpha)
    .onAreaChange((_old: Area, area: Area) => {
      const w: number = Number(area.width) || 0;
      if (w > 0 && Math.abs(w - this.containerW) >= 1) {
        this.containerW = w;
      }
    })
  }
}
