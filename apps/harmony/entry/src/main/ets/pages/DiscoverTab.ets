import { router } from '@kit.ArkUI';
import { httpPost } from '../common/Http';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { image } from '@kit.ImageKit';
import { GalleryPreviewItem as GalleryCardItem, galleryPreview, galleryOutfitCards, isPrivateGallery, GalleryRequest } from '../common/GalleryRequest';
import { NavBarWatch } from '../common/NavBarWatch';
import { GlassBox, GlassIcon, PageTitle } from '../view/GlassKit';
import { TonightLauncher } from '../view/Tonight';
import {
  AnalyzedFilmItem, PlotTagItem, PlotTagPageParams, StoryModeParams,
  fetchAnalyzedFilmsEx, fetchPlotTags
} from '../common/ChaptersApi';

@Component
export struct GalleryPhoto {
  @Prop @Watch('reset') src: string = '';
  @State picture: image.PixelMap | undefined = undefined;
  private loader: GalleryRequest = new GalleryRequest();
  private visible: boolean = false;
  aboutToDisappear(): void {
    this.visible = false;
    this.clear();
  }
  private clear(): void {
    this.picture = undefined;
    this.loader.cancel();
  }
  private load(): void {
    if (this.visible && isPrivateGallery(this.src)) {
      this.loader.start(this.src, (map: image.PixelMap | undefined): void => { this.picture = map; });
    }
  }
  reset(): void {
    this.clear();
    this.load();
  }
  build() {
    Stack() {
      if (this.src.length > 0 && !isPrivateGallery(this.src)) {
        Image(this.src).width('100%').height('100%').objectFit(ImageFit.Cover)
      } else if (this.picture !== undefined) {
        Image(this.picture).width('100%').height('100%').objectFit(ImageFit.Cover)
      }
    }
    .width('100%').height('100%').backgroundColor(Theme.CARD_HI)
    .onVisibleAreaChange([0.0], (_isVisible: boolean, currentRatio: number): void => {
      const shown: boolean = currentRatio > 0;
      if (shown === this.visible) {
        return;
      }
      this.visible = shown;
      if (shown) {
        this.load();
      } else {
        this.clear();
      }
    })
  }
}

interface DiscoverShortcut {
  key: string;
  title: string;
  sub: string;
  icon: Resource;
  accent: string;
}

const DISCOVER_SHORTCUTS: DiscoverShortcut[] = [
  { key: 'gallery', title: '视觉画廊', sub: '穿搭与造型墙', icon: $r('sys.symbol.paintpalette'), accent: '#F472B6' },
  { key: 'story', title: '故事书架', sub: '桥段与轻小说', icon: $r('sys.symbol.book'), accent: '#FBBF24' },
  { key: 'drama', title: '热门短剧', sub: '竖屏连续追更', icon: $r('sys.symbol.film'), accent: '#FB7185' },
  { key: 'creators', title: '国产/网黄', sub: '博主与热门合集', icon: $r('sys.symbol.person_2'), accent: '#A78BFA' },
  { key: 'radar', title: '订阅雷达', sub: '新作追踪与挑片', icon: $r('sys.symbol.dot_radiowaves_left_and_right'), accent: '#34D399' },
  { key: 'arrivals', title: '离开期间', sub: '最近新增入库', icon: $r('sys.symbol.wand_and_stars'), accent: '#60A5FA' },
  { key: 'facets', title: '分类标签', sub: '标签系列与厂牌', icon: $r('sys.symbol.square_grid_2x2'), accent: '#F59E0B' },
  { key: 'shorts', title: '刷一刷', sub: '全屏随机短片流', icon: $r('sys.symbol.play_circle'), accent: '#E879F9' }
];

@Component
export struct DiscoverTab {
  @Prop @Watch('onRefresh') refreshKey: number = 0;
  @StorageProp('amaneTopInset') topInset: number = 30;
  @State galleryCards: GalleryCardItem[] = [];
  @State plotTags: PlotTagItem[] = [];
  @State books: AnalyzedFilmItem[] = [];
  @State pulling: boolean = false;
  @State loading: boolean = true;
  private loadingInFlight: boolean = false;
  private lastLoadAt: number = 0;
  private navStack: NavPathStack = new NavPathStack();
  private sc: Scroller = new Scroller();

  aboutToAppear(): void {
    this.loadAll();
  }

  onRefresh(): void {
    if (this.refreshKey <= 0) {
      return;
    }
    this.loadAll();
  }

  private async loadAll(): Promise<void> {
    if (!Store.I.ready || Store.I.user.length === 0) {
      this.loading = false;
      this.pulling = false;
      return;
    }
    const now: number = Date.now();
    if (this.loadingInFlight || (!this.pulling && this.galleryCards.length > 0 && now - this.lastLoadAt < 5000)) {
      this.pulling = false;
      return;
    }
    this.loadingInFlight = true;
    this.lastLoadAt = now;
    try {
      await Promise.all([
        this.loadGallery(),
        this.loadPlots(),
        this.loadBooks()
      ]);
    } finally {
      this.loadingInFlight = false;
      this.loading = false;
      this.pulling = false;
    }
  }

  private async loadGallery(): Promise<void> {
    const session = Store.I.captureSession();
    try {
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/gallery/browse`,
        Store.I.token,
        JSON.stringify({ view: 'outfit', limit: 12 }),
        15000
      );
      if (Store.I.isSessionCurrent(session)) {
        this.galleryCards = galleryOutfitCards(raw);
      }
    } catch (_err) {
      // 忽略网络错误
    }
  }

  private async loadPlots(): Promise<void> {
    try {
      const list: PlotTagItem[] = await fetchPlotTags(true, 16, '');
      this.plotTags = list.slice(0, 10);
    } catch (_err) {
      // 忽略
    }
  }

  private async loadBooks(): Promise<void> {
    try {
      const resp = await fetchAnalyzedFilmsEx(8, 0, '', 'books', 'recent', '');
      this.books = resp.items;
    } catch (_err) {
      // 忽略
    }
  }

  private openShortcut(key: string): void {
    if (key === 'gallery') {
      router.pushUrl({ url: 'pages/VisualChannelsPage' });
    } else if (key === 'story') {
      router.pushUrl({ url: 'pages/AnalyzedFilmsPage' });
    } else if (key === 'drama') {
      router.pushUrl({ url: 'pages/ShortDramaPage', params: { browse: true } });
    } else if (key === 'creators') {
      router.pushUrl({ url: 'pages/CreatorsPage' });
    } else if (key === 'radar') {
      router.pushUrl({ url: 'pages/RadarPage' });
    } else if (key === 'arrivals') {
      router.pushUrl({ url: 'pages/ArrivalsPage' });
    } else if (key === 'facets') {
      router.pushUrl({ url: 'pages/FacetsHubPage' });
    } else if (key === 'shorts') {
      AppStorage.setOrCreate<string>('minusCmd', 'open');
    }
  }

  private cardCoverOf(card: GalleryCardItem): string {
    const raw: string = card.covers !== undefined && card.covers.length > 0 && card.covers[0].length > 0
      ? card.covers[0]
      : (card.cover !== undefined && card.cover.length > 0
        ? card.cover
        : (card.image !== undefined && card.image.length > 0 ? card.image : ''));
    return raw.length > 0 ? galleryPreview(raw, 480) : '';
  }

  private barH(): number {
    return this.topInset + 56;
  }

  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleBar();
      },
      height: this.barH()
    };
  }

  @Builder
  TitleBar() {
    Column() {
      Row({ space: 8 }) {
        GlassBox({ radius: 23, padH: 15, padV: 9, mat: true, tint: '' }) {
          PageTitle({ text: '发现', fs: 20 })
        }
        Blank()
        GlassBox({
          radius: 21,
          padH: 12,
          padV: 0,
          mat: true,
          tint: '',
          onTap: () => {
            router.pushUrl({ url: 'ext/actors/CastFinderPage' });
          }
        }) {
          Row({ space: 5 }) {
            SymbolGlyph($r('sys.symbol.slider_horizontal_2'))
              .fontSize(14)
              .fontColor(['#FFFFFF'])
            Text('高级筛选')
              .fontSize(12.5)
              .fontWeight(FontWeight.Medium)
              .fontColor('#FFFFFF')
          }
          .height(42)
          .alignItems(VerticalAlign.Center)
        }
        TonightLauncher()
        GlassIcon({
          icon: $r('app.media.ic_search'),
          iconSize: 18,
          boxW: 42,
          boxH: 42,
          radius: 21,
          mat: true,
          tint: '',
          onTap: () => {
            router.pushUrl({ url: 'pages/SearchPage' });
          }
        })
      }
      .width('100%')
      .height(46)
      .alignItems(VerticalAlign.Center)
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.topInset + 6, left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
  }

  @Builder
  SectionTitleRow(title: string, subtitle: string, moreLabel: string, onMore: () => void) {
    Row() {
      Column({ space: 2 }) {
        Text(title)
          .fontSize(16.5)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
        if (subtitle.length > 0) {
          Text(subtitle)
            .fontSize(11)
            .fontColor(Theme.TEXT_FAINT)
        }
      }
      .alignItems(HorizontalAlign.Start)
      .layoutWeight(1)

      if (moreLabel.length > 0) {
        Text(moreLabel)
          .fontSize(12)
          .fontColor(Theme.ACCENT_INK)
          .padding({ left: 8, top: 4, bottom: 4 })
          .onClick(() => {
            onMore();
          })
      }
    }
    .width('100%')
    .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
    .alignItems(VerticalAlign.Center)
  }

  build() {
    Navigation(this.navStack) {
      Refresh({ refreshing: $$this.pulling }) {
        Scroll(this.sc) {
          Column({ space: 18 }) {
            Blank().height(this.barH() + 8)

            // 1. 全玩法直达 2x4 精致网格
            Grid() {
              ForEach(DISCOVER_SHORTCUTS, (sc: DiscoverShortcut) => {
                GridItem() {
                  Row({ space: 10 }) {
                    Stack({ alignContent: Alignment.Center }) {
                      SymbolGlyph(sc.icon)
                        .fontSize(17)
                        .fontColor([sc.accent])
                    }
                    .width(34)
                    .height(34)
                    .borderRadius(10)
                    .backgroundColor('#1AFFFFFF')

                    Column({ space: 2 }) {
                      Text(sc.title)
                        .fontSize(13.5)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.TEXT)
                        .maxLines(1)
                      Text(sc.sub)
                        .fontSize(10.5)
                        .fontColor(Theme.TEXT_FAINT)
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                    }
                    .alignItems(HorizontalAlign.Start)
                    .layoutWeight(1)
                  }
                  .width('100%')
                  .padding({ left: 11, right: 10, top: 11, bottom: 11 })
                  .backgroundColor(Theme.CARD)
                  .borderRadius(14)
                  .border({ width: 0.75, color: Theme.STROKE })
                  .onClick(() => {
                    this.openShortcut(sc.key);
                  })
                }
              }, (sc: DiscoverShortcut) => `dsc-${sc.key}`)
            }
            .columnsTemplate('1fr 1fr')
            .columnsGap(10)
            .rowsGap(10)
            .width('100%')
            .height(268)
            .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })

            // 2. 视觉画廊 · 穿搭与造型精选
            if (this.galleryCards.length > 0) {
              Column({ space: 10 }) {
                this.SectionTitleRow('视觉画廊 · 造型精选', '按穿搭、外观与场景探索清晰剧照', '全部画廊 ›', () => {
                  router.pushUrl({ url: 'pages/VisualChannelsPage' });
                })
                Scroll() {
                  Row({ space: 12 }) {
                    ForEach(this.galleryCards, (card: GalleryCardItem, idx: number) => {
                      Stack({ alignContent: Alignment.BottomStart }) {
                        if (this.cardCoverOf(card).length > 0) {
                          GalleryPhoto({ src: this.cardCoverOf(card) })
                            .width('100%')
                            .height('100%')
                        } else {
                          Column()
                            .width('100%')
                            .height('100%')
                            .backgroundColor(Theme.CARD_HI)
                        }
                        Column()
                          .width('100%')
                          .height('100%')
                          .linearGradient({
                            angle: 180,
                            colors: [['#00000000', 0.3], ['#D90B0B10', 1.0]]
                          })
                        Row({ space: 6 }) {
                          Text(card.name !== undefined ? card.name : (card.term !== undefined ? card.term : '造型'))
                            .fontSize(13.5)
                            .fontWeight(FontWeight.Bold)
                            .fontColor('#FFFFFF')
                            .maxLines(1)
                            .layoutWeight(1)
                          if (card.count !== undefined && card.count > 0) {
                            Text(`${card.count} 张`)
                              .fontSize(10)
                              .fontColor(Theme.ACCENT_INK)
                              .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                              .backgroundColor(Theme.accentAlpha(0.26))
                              .borderRadius(8)
                          }
                        }
                        .width('100%')
                        .padding({ left: 10, right: 10, bottom: 9 })
                      }
                      .width(204)
                      .height(118)
                      .borderRadius(12)
                      .clip(true)
                      .border({ width: 0.65, color: '#26FFFFFF' })
                      .onClick(() => {
                        router.pushUrl({
                          url: 'pages/VisualChannelsPage',
                          params: { termId: card.term !== undefined ? card.term : '', termName: card.name !== undefined ? card.name : '' }
                        });
                      })
                    }, (card: GalleryCardItem, idx: number) => `dgc-${card.term || card.id || idx}`)
                  }
                  .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
                }
                .scrollable(ScrollDirection.Horizontal)
                .scrollBar(BarState.Off)
                .width('100%')
                .height(122)
              }
              .width('100%')
            }

            // 3. 热门剧情桥段
            if (this.plotTags.length > 0) {
              Column({ space: 10 }) {
                this.SectionTitleRow('热门剧情桥段', '按高能情节直达对应片段', '全部桥段 ›', () => {
                  router.pushUrl({ url: 'pages/AnalyzedFilmsPage', params: { initialStage: 'tropes' } });
                })
                Scroll() {
                  Row({ space: 12 }) {
                    ForEach(this.plotTags, (pt: PlotTagItem) => {
                      Stack({ alignContent: Alignment.BottomStart }) {
                        if (pt.covers !== undefined && pt.covers.length > 0) {
                          Image(Store.I.img(pt.covers[0]))
                            .width('100%')
                            .height('100%')
                            .objectFit(ImageFit.Cover)
                        } else if (pt.cover !== undefined && pt.cover.length > 0) {
                          Image(Store.I.img(pt.cover))
                            .width('100%')
                            .height('100%')
                            .objectFit(ImageFit.Cover)
                        } else {
                          Column()
                            .width('100%')
                            .height('100%')
                            .backgroundColor(Theme.CARD_HI)
                        }
                        Column()
                          .width('100%')
                          .height('100%')
                          .linearGradient({
                            angle: 180,
                            colors: [['#00000000', 0.25], ['#E60B0B10', 1.0]]
                          })
                        Column({ space: 3 }) {
                          Row({ space: 6 }) {
                            Text(`# ${pt.name}`)
                              .fontSize(13.5)
                              .fontWeight(FontWeight.Bold)
                              .fontColor('#FFFFFF')
                              .maxLines(1)
                              .layoutWeight(1)
                            Text(`${pt.count || 0} 部`)
                              .fontSize(10)
                              .fontColor(Theme.ACCENT_INK)
                              .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                              .backgroundColor(Theme.accentAlpha(0.24))
                              .borderRadius(8)
                          }
                          .width('100%')
                          if (pt.hook_quote !== undefined && pt.hook_quote.length > 0) {
                            Text(`“${pt.hook_quote}”`)
                              .fontSize(10.5)
                              .fontColor('#D4FFFFFF')
                              .maxLines(1)
                              .textOverflow({ overflow: TextOverflow.Ellipsis })
                              .width('100%')
                          }
                        }
                        .width('100%')
                        .padding({ left: 10, right: 10, bottom: 9 })
                        .alignItems(HorizontalAlign.Start)
                      }
                      .width(224)
                      .height(122)
                      .borderRadius(12)
                      .clip(true)
                      .border({ width: 0.65, color: '#26FFFFFF' })
                      .onClick(() => {
                        const pp: PlotTagPageParams = { tagId: pt.id, tagName: pt.name };
                        router.pushUrl({ url: 'pages/PlotTagPage', params: pp });
                      })
                    }, (pt: PlotTagItem) => `dpt-${pt.id}`)
                  }
                  .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
                }
                .scrollable(ScrollDirection.Horizontal)
                .scrollBar(BarState.Off)
                .width('100%')
                .height(126)
              }
              .width('100%')
            }

            // 4. 视觉小说书架精选
            if (this.books.length > 0) {
              Column({ space: 10 }) {
                this.SectionTitleRow('视觉小说书架', '已改编成册的沉浸图文轻小说', '进入书架 ›', () => {
                  router.pushUrl({ url: 'pages/AnalyzedFilmsPage', params: { initialStage: 'books' } });
                })
                Scroll() {
                  Row({ space: 12 }) {
                    ForEach(this.books, (bk: AnalyzedFilmItem) => {
                      Column({ space: 6 }) {
                        Stack({ alignContent: Alignment.BottomStart }) {
                          Image(Store.I.img(bk.poster.length > 0 ? bk.poster : bk.fanart))
                            .width('100%')
                            .height('100%')
                            .objectFit(ImageFit.Cover)
                          Column()
                            .width('100%')
                            .height(52)
                            .linearGradient({
                              angle: 180,
                              colors: [['#00000000', 0.0], ['#E6100C12', 1.0]]
                            })
                          Text(bk.number)
                            .fontSize(10)
                            .fontColor('#E6BC7B')
                            .padding({ left: 8, bottom: 6 })
                        }
                        .width(116)
                        .height(162)
                        .borderRadius(10)
                        .clip(true)
                        .border({ width: 0.6, color: '#33E6BC7B' })

                        Text(bk.story_title !== undefined && bk.story_title.length > 0 ? bk.story_title : bk.title)
                          .fontSize(11.5)
                          .fontWeight(FontWeight.Medium)
                          .fontColor(Theme.TEXT)
                          .maxLines(2)
                          .textOverflow({ overflow: TextOverflow.Ellipsis })
                          .width(116)
                      }
                      .alignItems(HorizontalAlign.Start)
                      .onClick(() => {
                        const sp: StoryModeParams = {
                          metaId: bk.metadata_id > 0 ? bk.metadata_id : (bk.id !== undefined ? bk.id : 0),
                          title: bk.story_title !== undefined && bk.story_title.length > 0 ? bk.story_title : bk.title,
                          number: bk.number,
                          fanart: bk.fanart,
                          poster: bk.poster
                        };
                        router.pushUrl({ url: 'pages/StoryModePage', params: sp });
                      })
                    }, (bk: AnalyzedFilmItem) => `dbk-${bk.id}`)
                  }
                  .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
                }
                .scrollable(ScrollDirection.Horizontal)
                .scrollBar(BarState.Off)
                .width('100%')
                .height(206)
              }
              .width('100%')
            }

            Blank().height(Theme.BOTTOM_SAFE + 24)
          }
          .width('100%')
        }
        .width('100%')
        .height('100%')
        .scrollBar(BarState.Off)
        .edgeEffect(EdgeEffect.Spring)
        .onScroll(() => {
          NavBarWatch.onOffset(this.sc.currentOffset().yOffset);
        })
      }
      .width('100%')
      .height('100%')
      .onRefreshing(() => {
        this.pulling = true;
        this.loadAll();
      })
    }
    .mode(NavigationMode.Stack)
    .hideBackButton(true)
    .hideToolBar(true)
    .title(this.titleConfig(), { barStyle: BarStyle.STACK })
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }
}
