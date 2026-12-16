import { router } from '@kit.ArkUI';
import { setPageFullScreen } from '../common/PageFullscreen';
import { httpGet, HttpError } from '../common/Http';
import { AccountSession, Store, trimBase } from '../common/Store';
import { Theme } from '../common/Theme';
import { Personalize } from '../common/Personalize';
import { BrowseResult, DetailParams, MediaItem } from '../common/Types';
import { safeItems } from '../common/Safe';
import { PosterCard } from '../view/PosterCard';
import { GlassBack, PageTitle } from '../view/GlassKit';
import { SettingsAmbientGlow } from '../view/SettingsKit';

const PAGE_SIZE: number = 48;

function mapRatingsError(err: Object): string {
  if (err instanceof HttpError) {
    if (err.code === 401) {
      return '登录状态已失效，请重新登录后再试。';
    }
    if (err.code === 403) {
      return '当前账号无权查看我的评分。';
    }
    if (err.code === 422) {
      return '未能核对影片的评分，请检查服务端版本后重试。';
    }
    if (err.code === 404 || err.code === 405 || err.code === 501) {
      return '当前服务端版本暂不支持我的评分，请升级后再试。';
    }
    if (err.code === 408 || err.code === 504) {
      return '请求超时，请检查网络后重试。';
    }
    if (err.code === 429) {
      return '操作过于频繁，请稍后再试。';
    }
    if (err.code >= 500) {
      return '服务端暂时繁忙，请稍后重试。';
    }
  }
  return '评分列表读取失败，请检查网络后重试。';
}

/**
 * 我的评分：已打分影片分页网格，支持按最近评分与评分高到低切换。
 */
@Entry
@Component
struct UserRatingsPage {
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('amaneCols') posterCols: number = 3;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaUserName') @Watch('onAccountChange') userName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountChange') userRole: string = '';
  @StorageProp('averaIsAdmin') @Watch('onAccountChange') storageAdmin: boolean = false;

  @State loggedOut: boolean = false;
  @State items: MediaItem[] = [];
  @State total: number = 0;
  @State sortKey: string = 'rated_at';
  @State pageOffset: number = 0;
  @State loaded: boolean = false;
  @State loading: boolean = false;
  @State error: string = '';
  @State pendingSort: string = '';
  @State pendingOffset: number = -1;

  private navStack: NavPathStack = new NavPathStack();
  private gridScroller: Scroller = new Scroller();
  private alive: boolean = false;
  private visible: boolean = false;
  private needsRefreshOnShow: boolean = false;
  private epoch: number = 0;
  private listSeq: number = 0;
  private boundSession: AccountSession = Store.I.captureSession();
  private boundBase: string = trimBase(Store.I.user);
  private boundUserName: string = '';

  aboutToAppear(): void {
    this.alive = true;
    this.visible = true;
    this.needsRefreshOnShow = false;
    this.resetForSession();
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
    this.visible = true;
    if (!this.hasSession()) {
      if (!this.loggedOut || this.items.length > 0 || !Store.I.isSessionCurrent(this.boundSession) ||
        trimBase(Store.I.user) !== this.boundBase || this.userName !== this.boundUserName) {
        this.resetForSession();
      }
      return;
    }
    if (this.loggedOut || !this.sessionMatchesCurrent()) {
      this.needsRefreshOnShow = false;
      this.resetForSession();
      return;
    }
    if (this.needsRefreshOnShow) {
      this.needsRefreshOnShow = false;
      this.loadPage(this.sortKey, this.pageOffset, false, true);
    } else if (!this.loaded && !this.loading && this.error.length === 0) {
      this.loadPage(this.sortKey, this.pageOffset, false, true);
    }
  }

  onPageHide(): void {
    this.visible = false;
    this.listSeq++;
    this.loading = false;
    this.needsRefreshOnShow = true;
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.visible = false;
    this.epoch++;
    this.listSeq++;
  }

  private hasSession(): boolean {
    return Store.I.ready && trimBase(Store.I.user).length > 0 && Store.I.token.trim().length > 0;
  }

  private sessionMatchesCurrent(): boolean {
    return Store.I.isSessionCurrent(this.boundSession) &&
      this.hasSession() &&
      trimBase(Store.I.user) === this.boundBase &&
      this.userName === this.boundUserName;
  }

  private onAccountChange(): void {
    if (!this.alive) {
      return;
    }
    if (!this.hasSession()) {
      if (!this.loggedOut || this.items.length > 0 || !Store.I.isSessionCurrent(this.boundSession) ||
        trimBase(Store.I.user) !== this.boundBase || this.userName !== this.boundUserName) {
        this.resetForSession();
      }
      return;
    }
    if (this.loggedOut || !this.sessionMatchesCurrent()) {
      this.resetForSession();
    }
  }

  private reqAlive(e: number, s: AccountSession, reqBase: string, reqToken: string): boolean {
    return this.alive &&
      this.visible &&
      e === this.epoch &&
      Store.I.isSessionCurrent(s) &&
      this.hasSession() &&
      trimBase(Store.I.user) === reqBase &&
      Store.I.token.trim() === reqToken &&
      this.userName === this.boundUserName;
  }

  private resetForSession(): void {
    this.epoch++;
    this.listSeq++;
    this.boundSession = Store.I.captureSession();
    this.boundBase = trimBase(Store.I.user);
    this.boundUserName = this.userName;
    this.items = [];
    this.total = 0;
    this.sortKey = 'rated_at';
    this.pageOffset = 0;
    this.loaded = false;
    this.loading = false;
    this.error = '';
    this.pendingSort = '';
    this.pendingOffset = -1;
    this.needsRefreshOnShow = false;
    if (!this.hasSession()) {
      this.loggedOut = true;
      return;
    }
    this.loggedOut = false;
    if (this.visible) {
      this.loadPage('rated_at', 0, false, true);
    }
  }

  private parseBrowseTotal(data: BrowseResult, offset: number, count: number): number {
    const raw: number = data.total;
    if (typeof raw === 'number' && isFinite(raw) && raw >= 0) {
      const t: number = Math.trunc(raw);
      if (count > 0 && t < offset + count) {
        return offset + count;
      }
      return t;
    }
    return offset + count;
  }

  private async fetchBrowsePage(base: string, token: string, sort: string, offset: number): Promise<BrowseResult> {
    const url: string = `${base}/api/user/browse?myrating=1&sort=${sort}&order=desc&limit=${PAGE_SIZE}&offset=${offset}`;
    const raw: string = await httpGet(url, token);
    const parsed: BrowseResult = JSON.parse(raw) as BrowseResult;
    if (!parsed || !Array.isArray(parsed.items)) {
      throw new HttpError(422, 'Invalid rating page');
    }
    // Outdated servers can silently ignore myrating and send the full library.
    for (let n: number = 0; n < parsed.items.length; n++) {
      const value: number | undefined = parsed.items[n].my_rating;
      if (typeof value !== 'number' || !Number.isInteger(value) || value < 1 || value > 5) {
        throw new HttpError(422, 'Expected rated titles');
      }
    }
    return parsed;
  }

  private rebindIfCurrent(e: number, seq: number): void {
    if (this.alive && this.visible && e === this.epoch && seq === this.listSeq &&
      !this.sessionMatchesCurrent()) {
      this.resetForSession();
    }
  }

  private async loadPage(
    targetSort: string,
    targetOffset: number,
    scrollTopOnSuccess: boolean,
    allowFallback: boolean
  ): Promise<void> {
    if (!this.hasSession()) {
      this.resetForSession();
      return;
    }
    const base: string = trimBase(Store.I.user);
    const token: string = Store.I.token.trim();
    const e: number = this.epoch;
    const s: AccountSession = this.boundSession;
    const seq: number = ++this.listSeq;
    let curOffset: number = targetOffset > 0 ? Math.trunc(targetOffset) : 0;
    const safeSort: string = targetSort === 'myrating' ? 'myrating' : 'rated_at';

    this.loading = true;
    this.error = '';
    this.pendingSort = safeSort;
    this.pendingOffset = curOffset;

    try {
      let data: BrowseResult = await this.fetchBrowsePage(base, token, safeSort, curOffset);
      if (seq !== this.listSeq) {
        return;
      }
      if (!this.reqAlive(e, s, base, token)) {
        this.rebindIfCurrent(e, seq);
        return;
      }
      let list: MediaItem[] = safeItems(data.items);
      let totalCount: number = this.parseBrowseTotal(data, curOffset, list.length);

      let hops: number = 0;
      while (allowFallback && curOffset > 0 && list.length === 0 && hops < 3) {
        hops++;
        if (totalCount <= 0) {
          curOffset = 0;
          totalCount = 0;
          break;
        }
        const fallbackOff: number = Math.floor((totalCount - 1) / PAGE_SIZE) * PAGE_SIZE;
        if (fallbackOff >= curOffset) {
          break;
        }
        curOffset = fallbackOff;
        this.pendingOffset = curOffset;
        data = await this.fetchBrowsePage(base, token, safeSort, curOffset);
        if (seq !== this.listSeq) {
          return;
        }
        if (!this.reqAlive(e, s, base, token)) {
          this.rebindIfCurrent(e, seq);
          return;
        }
        list = safeItems(data.items);
        totalCount = this.parseBrowseTotal(data, curOffset, list.length);
      }

      if (curOffset > 0 && list.length === 0 && totalCount <= 0) {
        curOffset = 0;
        totalCount = 0;
      }

      const prevSort: string = this.sortKey;
      const prevOffset: number = this.pageOffset;
      this.sortKey = safeSort;
      this.pageOffset = curOffset;
      this.items = list;
      this.total = totalCount;
      this.loaded = true;
      this.error = '';
      this.pendingSort = '';
      this.pendingOffset = -1;

      if (scrollTopOnSuccess || prevSort !== safeSort || prevOffset !== curOffset) {
        this.scrollTop();
      }
    } catch (err) {
      if (seq !== this.listSeq) {
        return;
      }
      if (!this.reqAlive(e, s, base, token)) {
        this.rebindIfCurrent(e, seq);
        return;
      }
      if (err instanceof HttpError && (err.code === 401 || err.code === 403)) {
        this.items = [];
        this.total = 0;
        this.pageOffset = 0;
        this.loaded = false;
      }
      this.error = mapRatingsError(err as Object);
    } finally {
      if (this.alive && e === this.epoch && seq === this.listSeq) {
        this.loading = false;
      }
    }
  }

  private scrollTop(): void {
    try {
      this.gridScroller.scrollToIndex(0);
    } catch (_e) {
      // 网格未挂载时忽略滚动异常
    }
  }

  private switchSort(nextSort: string): void {
    if (!this.hasSession()) {
      return;
    }
    if (nextSort !== 'rated_at' && nextSort !== 'myrating') {
      return;
    }
    if (nextSort === this.sortKey && this.pendingSort.length === 0 && !this.loading && this.error.length === 0) {
      return;
    }
    if (this.loading && this.pendingSort === nextSort && this.pendingOffset === 0) {
      return;
    }
    this.loadPage(nextSort, 0, true, true);
  }

  private hasNextPage(): boolean {
    return this.items.length > 0 && this.pageOffset + this.items.length < this.total;
  }

  private showPager(): boolean {
    return !this.loggedOut && this.items.length > 0 && (this.pageOffset > 0 || this.hasNextPage());
  }

  private currentPageNum(): number {
    return Math.floor(this.pageOffset / PAGE_SIZE) + 1;
  }

  private totalPageCount(): number {
    const minPages: number = this.currentPageNum();
    const byTotal: number = this.total > 0 ? Math.ceil(this.total / PAGE_SIZE) : 1;
    return Math.max(minPages, byTotal);
  }

  private goPrev(): void {
    if (this.loading || this.pageOffset <= 0 || !this.hasSession()) {
      return;
    }
    const prev: number = Math.max(0, this.pageOffset - PAGE_SIZE);
    this.loadPage(this.sortKey, prev, true, true);
  }

  private goNext(): void {
    if (this.loading || !this.hasNextPage() || !this.hasSession()) {
      return;
    }
    const next: number = this.pageOffset + PAGE_SIZE;
    this.loadPage(this.sortKey, next, true, true);
  }

  private retryLoad(): void {
    if (!this.hasSession()) {
      this.resetForSession();
      return;
    }
    const targetSort: string = this.pendingSort.length > 0 ? this.pendingSort : this.sortKey;
    const targetOff: number = this.pendingOffset >= 0 ? this.pendingOffset : this.pageOffset;
    const shouldScroll: boolean = targetSort !== this.sortKey || targetOff !== this.pageOffset;
    this.loadPage(targetSort, targetOff, shouldScroll, true);
  }

  private open(id: number): void {
    if (!this.sessionMatchesCurrent()) {
      this.resetForSession();
      return;
    }
    if (id <= 0) {
      return;
    }
    const p: DetailParams = { id: id };
    router.pushUrl({ url: 'pages/DetailPage', params: p });
  }

  private openMemories(): void {
    router.pushUrl({ url: 'pages/MyMemoriesPage' });
  }

  private cardKey(item: MediaItem): string {
    const rating: number = item.my_rating === undefined ? 0 : Math.trunc(item.my_rating);
    const pos: number = isFinite(item.position) ? Math.trunc(item.position) : 0;
    return `ur-${this.epoch}-${item.id}-${rating}-${pos}`;
  }

  private barH(): number {
    return this.topInset + 46;
  }

  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleBar();
      },
      height: 46 + this.topInset
    };
  }

  @Builder
  TitleBar() {
    Column() {
      Row({ space: 10 }) {
        GlassBack({
          mat: true,
          onTap: () => {
            router.back();
          }
        })
        PageTitle({ text: '我的评分', fs: 18 })
        Blank()
        if (!this.loggedOut) {
          Row({ space: 4 }) {
            SymbolGlyph($r('sys.symbol.bookmark'))
              .fontSize(12)
              .fontColor([Theme.ACCENT_INK])
            Text('搜观影记录')
              .fontSize(11.5)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .maxLines(1)
          }
          .alignItems(VerticalAlign.Center)
          .padding({ left: 10, right: 11, top: 6, bottom: 6 })
          .backgroundColor(Theme.accentAlpha(0.18))
          .border({ width: 0.6, color: Theme.inkAlpha(0.42) })
          .borderRadius(Theme.R_PILL)
          .flexShrink(0)
          .onClick(() => {
            this.openMemories();
          })
        }
      }
      .height(46)
      .alignItems(VerticalAlign.Center)
      .width('100%')
      .padding({ left: 8, right: Theme.PAGE_PAD })
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.topInset })
  }

  @Builder
  SortPill(key: string, label: string) {
    Text(label)
      .fontSize(11.5)
      .fontWeight(this.sortKey === key ? FontWeight.Medium : FontWeight.Normal)
      .fontColor(this.sortKey === key ? Theme.ACCENT_INK : Theme.TEXT_DIM)
      .maxLines(1)
      .flexShrink(0)
      .padding({ left: 10, right: 10, top: 5, bottom: 5 })
      .backgroundColor(this.sortKey === key ? Theme.accentAlpha(0.18) : Theme.CARD)
      .border({
        width: this.sortKey === key ? 0.75 : 0.6,
        color: this.sortKey === key ? Theme.inkAlpha(0.42) : Theme.STROKE
      })
      .borderRadius(Theme.R_PILL)
      .opacity(this.loading ? 0.7 : 1)
      .onClick(() => {
        this.switchSort(key);
      })
  }

  @Builder
  StateBox(msg: string, sub: string, isErr: boolean, btn: string, onBtn: () => void) {
    Column({ space: 10 }) {
      if (!isErr) {
        SymbolGlyph($r('sys.symbol.star_fill'))
          .fontSize(28)
          .fontColor([Theme.TEXT_FAINT])
      }
      Text(msg)
        .fontSize(14)
        .fontWeight(FontWeight.Medium)
        .fontColor(isErr ? Theme.DANGER : Theme.TEXT)
        .textAlign(TextAlign.Center)
      if (sub.length > 0) {
        Text(sub)
          .fontSize(11.5)
          .fontColor(Theme.TEXT_FAINT)
          .textAlign(TextAlign.Center)
          .lineHeight(18)
          .padding({ left: 24, right: 24 })
      }
      if (btn.length > 0) {
        Text(btn)
          .fontSize(13)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.ON_ACCENT)
          .padding({ left: 18, right: 18, top: 8, bottom: 8 })
          .borderRadius(Theme.R_PILL)
          .linearGradient(Theme.ctaGradient())
          .onClick(() => {
            onBtn();
          })
      }
    }
    .width('100%')
    .layoutWeight(1)
    .justifyContent(FlexAlign.Center)
    .alignItems(HorizontalAlign.Center)
    .padding({ left: 20, right: 20 })
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()

        Column() {
          Blank().height(this.barH() + 4)

          if (!this.loggedOut && this.items.length > 0) {
            Row({ space: 8 }) {
              Row({ space: 6 }) {
                Text(`共 ${this.total} 部`)
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                  .fontFeature('"tnum" 1')
                  .maxLines(1)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                if (this.loading) {
                  LoadingProgress()
                    .width(14)
                    .height(14)
                    .color(Theme.ACCENT_INK)
                }
              }
              .alignItems(VerticalAlign.Center)
              .layoutWeight(1)

              Row({ space: 6 }) {
                this.SortPill('rated_at', '最近评分')
                this.SortPill('myrating', '高分在前')
              }
              .alignItems(VerticalAlign.Center)
              .flexShrink(0)
            }
            .width('100%')
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 10 })
            .alignItems(VerticalAlign.Center)
          }

          if (!this.loggedOut && this.error.length > 0 && this.items.length > 0) {
            Row({ space: 8 }) {
              Text(this.error)
                .fontSize(12)
                .fontColor(Theme.DANGER)
                .layoutWeight(1)
                .maxLines(2)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
              Text('重试')
                .fontSize(11.5)
                .fontColor(Theme.TEXT)
                .flexShrink(0)
                .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                .backgroundColor(Theme.CARD_HI)
                .border({ width: 0.5, color: Theme.STROKE })
                .borderRadius(Theme.R_PILL)
                .onClick(() => {
                  this.retryLoad();
                })
            }
            .width('100%')
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
            .alignItems(VerticalAlign.Center)
          }

          if (this.loggedOut) {
            this.StateBox('请先登录账号', '登录有效账号后可查看你的影片评分列表。', false, '', () => {})
          } else if (!this.loaded && this.error.length === 0 && this.items.length === 0) {
            Column() {
              LoadingProgress()
                .width(26)
                .height(26)
                .color(Theme.ACCENT_INK)
            }
            .width('100%')
            .layoutWeight(1)
            .justifyContent(FlexAlign.Center)
          } else if (this.error.length > 0 && this.items.length === 0) {
            this.StateBox(this.error, '', true, '重试', () => {
              this.retryLoad();
            })
          } else if (this.items.length === 0) {
            if (this.pageOffset > 0) {
              this.StateBox('当前页已无更多评分', '评分记录可能已更新，可回到第一页查看。', false, '回到第一页', () => {
                this.loadPage(this.sortKey, 0, true, true);
              })
            } else {
              this.StateBox('还没有评过分的影片', '在影片详情页打星后，会按评分时间和星级排在这里', false, '', () => {})
            }
          } else {
            Grid(this.gridScroller) {
              ForEach(this.items, (item: MediaItem) => {
                GridItem() {
                  PosterCard({
                    item: item,
                    fluid: true,
                    showDate: true,
                    showMyStars: true,
                    onTap: () => {
                      this.open(item.id);
                    }
                  })
                }
              }, (item: MediaItem) => this.cardKey(item))
            }
            .columnsTemplate(Personalize.colsTemplate(this.posterCols))
            .gesture(PinchGesture({ fingers: 2 }).onActionEnd((event: GestureEvent) => {
              Personalize.zoom(event.scale);
            }))
            .columnsGap(10)
            .rowsGap(14)
            .width('100%')
            .layoutWeight(1)
            .cachedCount(6, true)
            .clipContent(ContentClipMode.SAFE_AREA)
            .padding({
              left: Theme.PAGE_PAD,
              right: Theme.PAGE_PAD,
              bottom: this.showPager() ? 14 : Theme.pageBottomSafe()
            })
            .opacity(this.loading ? 0.72 : 1)
            .scrollBar(BarState.Off)
            .edgeEffect(EdgeEffect.Spring)
          }

          if (this.showPager()) {
            Column() {
              Divider()
                .color(Theme.STROKE)
                .strokeWidth(0.6)
              Row({ space: 8 }) {
                Text('上一页')
                  .fontSize(12)
                  .fontColor(this.pageOffset > 0 ? Theme.TEXT : Theme.TEXT_FAINT)
                  .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                  .backgroundColor(Theme.CARD)
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(Theme.R_PILL)
                  .opacity(this.pageOffset === 0 || this.loading ? 0.4 : 1)
                  .onClick(() => {
                    this.goPrev();
                  })
                Blank()
                Text(`第 ${this.currentPageNum()} / ${this.totalPageCount()} 页`)
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_DIM)
                  .fontFeature('"tnum" 1')
                Blank()
                Text('下一页')
                  .fontSize(12)
                  .fontColor(this.hasNextPage() ? Theme.TEXT : Theme.TEXT_FAINT)
                  .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                  .backgroundColor(Theme.CARD)
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(Theme.R_PILL)
                  .opacity(!this.hasNextPage() || this.loading ? 0.4 : 1)
                  .onClick(() => {
                    this.goNext();
                  })
              }
              .width('100%')
              .padding({
                left: Theme.PAGE_PAD,
                right: Theme.PAGE_PAD,
                top: 10,
                bottom: 10 + Theme.navInset()
              })
              .alignItems(VerticalAlign.Center)
            }
            .width('100%')
            .backgroundColor(Theme.BG_RAISED)
          }
        }
        .width('100%')
        .height('100%')
      }
      .width('100%')
      .height('100%')
      .backgroundColor(Theme.BG)
    }
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
    .mode(NavigationMode.Stack)
    .hideBackButton(true)
    .hideToolBar(true)
    .title(this.titleConfig(), { barStyle: BarStyle.STACK })
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }
}
