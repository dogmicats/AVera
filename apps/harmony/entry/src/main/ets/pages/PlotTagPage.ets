import { promptAction, router } from '@kit.ArkUI';
import { setPageFullScreen } from '../common/PageFullscreen';
import { Theme } from '../common/Theme';
import { AccountSession, Store } from '../common/Store';
import { DetailParams, MediaItem } from '../common/Types';
import { GlassBack, PageTitle } from '../view/GlassKit';
import { PosterCard } from '../view/PosterCard';
import {
  ChapterTargetResp, PlotTagItem, PlotTagMediaResp, PlotTagPageParams, PlotTagSceneItem,
  collectPlotCovers, fetchChapterTarget, fetchPlotTagMedia, fetchPlotTags, formatMs, plotTagDisplayCount
} from '../common/ChaptersApi';

/**
 * 剧情桥段横版图片卡：双缓冲渐进渐出轮播（750ms EaseInOut，无重复胶囊，坏图顺延下一张，无图落文字与台词）。
 */
@Component
struct TropePosterCard {
  @Prop title: string = '';
  @Prop count: number = 0;
  @Prop quote: string = '';
  @Prop @Watch('onTickOrCovers') covers: string[] = [];
  @Prop fallbackCover: string = '';
  @Prop @Watch('onTickOrCovers') tick: number = 0;
  @Prop stagger: number = 0;
  onTap: () => void = () => {};

  @State private urlA: string = '';
  @State private urlB: string = '';
  @State private showB: boolean = false;
  private pendingUrl: string = '';
  private failedUrls: Set<string> = new Set<string>();

  private pool(): string[] {
    const raw: string[] = collectPlotCovers(this.covers, this.fallbackCover);
    const out: string[] = [];
    for (let i = 0; i < raw.length; i++) {
      if (!this.failedUrls.has(raw[i])) {
        out.push(raw[i]);
      }
    }
    return out;
  }

  aboutToAppear(): void {
    const list: string[] = this.pool();
    if (list.length > 0) {
      this.urlA = list[this.stagger % list.length];
      this.showB = false;
      if (list.length > 1) {
        this.urlB = list[(this.stagger + 1) % list.length];
      }
    }
  }

  private onTickOrCovers(): void {
    const list: string[] = this.pool();
    if (list.length === 0) {
      this.urlA = '';
      this.urlB = '';
      this.showB = false;
      this.pendingUrl = '';
      return;
    }
    if (this.urlA.length === 0 && this.urlB.length === 0) {
      this.urlA = list[this.stagger % list.length];
      this.showB = false;
      return;
    }
    if (list.length <= 1) {
      if (list.length === 1 && (this.showB ? this.urlB : this.urlA) !== list[0]) {
        this.urlA = list[0];
        this.urlB = '';
        this.showB = false;
        this.pendingUrl = '';
      }
      return;
    }
    const targetUrl: string = list[(this.tick + this.stagger) % list.length];
    const currentUrl: string = this.showB ? this.urlB : this.urlA;
    if (targetUrl === currentUrl) {
      return;
    }
    if (!this.showB) {
      if (this.urlB === targetUrl) {
        this.pendingUrl = '';
        animateTo({ duration: 750, curve: Curve.EaseInOut }, () => {
          this.showB = true;
        });
      } else {
        this.pendingUrl = targetUrl;
        this.urlB = targetUrl;
      }
    } else {
      if (this.urlA === targetUrl) {
        this.pendingUrl = '';
        animateTo({ duration: 750, curve: Curve.EaseInOut }, () => {
          this.showB = false;
        });
      } else {
        this.pendingUrl = targetUrl;
        this.urlA = targetUrl;
      }
    }
  }

  private finishSwap(loadedUrl: string, toShowB: boolean): void {
    if (this.pendingUrl.length > 0 && this.pendingUrl === loadedUrl && this.showB !== toShowB) {
      this.pendingUrl = '';
      animateTo({ duration: 750, curve: Curve.EaseInOut }, () => {
        this.showB = toShowB;
      });
    }
  }

  private onLayerError(isB: boolean): void {
    const badUrl: string = isB ? this.urlB : this.urlA;
    if (badUrl.length > 0) {
      this.failedUrls.add(badUrl);
    }
    if (this.pendingUrl === badUrl) {
      this.pendingUrl = '';
    }
    if (isB) {
      this.urlB = '';
    } else {
      this.urlA = '';
    }
    const list: string[] = this.pool();
    if (list.length === 0) {
      this.urlA = '';
      this.urlB = '';
      this.showB = false;
      this.pendingUrl = '';
      return;
    }
    if (this.showB === isB) {
      const otherUrl: string = isB ? this.urlA : this.urlB;
      if (otherUrl.length > 0 && !this.failedUrls.has(otherUrl)) {
        this.showB = !isB;
        return;
      }
      const nextUrl: string = list[0];
      if (isB) {
        this.urlB = nextUrl;
        this.showB = true;
      } else {
        this.urlA = nextUrl;
        this.showB = false;
      }
      return;
    }
    const visibleUrl: string = this.showB ? this.urlB : this.urlA;
    let altUrl: string = '';
    for (let i = 0; i < list.length; i++) {
      if (list[i] !== visibleUrl) {
        altUrl = list[i];
        break;
      }
    }
    if (altUrl.length > 0) {
      this.pendingUrl = altUrl;
      if (isB) {
        this.urlB = altUrl;
      } else {
        this.urlA = altUrl;
      }
    }
  }

  build() {
    Stack({ alignContent: Alignment.BottomStart }) {
      Column()
        .width('100%')
        .height(128)
        .borderRadius(14)
        .linearGradient({
          angle: 135,
          colors: [[Theme.CARD_HI, 0], [Theme.CARD, 1]]
        })

      if (this.urlA.length > 0) {
        Image(Store.I.img(this.urlA))
          .width('100%')
          .height(128)
          .objectFit(ImageFit.Cover)
          .borderRadius(14)
          .opacity(this.showB ? 0 : 1)
          .onComplete((ev) => {
            if (ev !== undefined && ev !== null && ev.loadingStatus === 1) {
              this.finishSwap(this.urlA, false);
            }
          })
          .onError(() => {
            this.onLayerError(false);
          })
      }
      if (this.urlB.length > 0) {
        Image(Store.I.img(this.urlB))
          .width('100%')
          .height(128)
          .objectFit(ImageFit.Cover)
          .borderRadius(14)
          .opacity(this.showB ? 1 : 0)
          .onComplete((ev) => {
            if (ev !== undefined && ev !== null && ev.loadingStatus === 1) {
              this.finishSwap(this.urlB, true);
            }
          })
          .onError(() => {
            this.onLayerError(true);
          })
      }

      if (this.urlA.length > 0 || this.urlB.length > 0) {
        Column()
          .width('100%')
          .height(128)
          .borderRadius(14)
          .linearGradient({
            angle: 180,
            colors: [[Color.Transparent, 0.22], [Theme.BG, 1.0]]
          })
          .hitTestBehavior(HitTestMode.None)
      }

      Text(`${this.count} 部`)
        .fontSize(9.5)
        .fontWeight(FontWeight.Medium)
        .fontColor(Theme.TEXT)
        .fontFeature('"tnum" 1')
        .padding({ left: 6, right: 6, top: 2.5, bottom: 2.5 })
        .backgroundColor(Theme.CARD)
        .border({ width: 0.5, color: Theme.inkAlpha(0.28) })
        .borderRadius(8)
        .position({ right: 8, top: 8 })

      Column({ space: 3 }) {
        Text(`# ${this.title}`)
          .fontSize(13.5)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
        if (this.quote.length > 0) {
          Text(`“${this.quote}”`)
            .fontSize(10)
            .fontColor(Theme.TEXT_DIM)
            .lineHeight(14)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }
      }
      .width('100%')
      .padding({ left: 10, right: 10, bottom: 9 })
      .alignItems(HorizontalAlign.Start)
    }
    .width('48.5%')
    .height(128)
    .margin({ bottom: 10 })
    .border({ width: 0.65, color: Theme.inkAlpha(0.22) })
    .borderRadius(14)
    .clip(true)
    .onClick(() => {
      this.onTap();
    })
  }
}

function emptyPlotScene(): PlotTagSceneItem {
  const out: PlotTagSceneItem = {
    metadata_id: 0,
    canonical_key: '',
    number: '',
    title: '',
    actors: [],
    studio: '',
    score: 0,
    poster: '',
    fanart: '',
    chapter_idx: 0,
    chapter_title: '',
    start_ms: 0,
    end_ms: 0,
    kind: '',
    quote_text: '',
    detail: '',
    thumb: ''
  };
  return out;
}

/**
 * 桥段片段横卡：仅使用横版关键帧（thumb -> fanart 顺延兜底，不回退影片竖海报），
 * 无图时以主题底+章节标题与台词承接；仅点片段画面触发直跳。
 */
@Component
struct SceneMomentCard {
  @Prop @Watch('onSceneChange') sc: PlotTagSceneItem = emptyPlotScene();
  @Prop fallbackTitle: string = '';
  @Prop jumping: boolean = false;
  onJump: () => void = () => {};
  onOpenDetail: () => void = () => {};

  @State private imgIdx: number = 0;

  private onSceneChange(): void {
    this.imgIdx = 0;
  }

  private horizontalCandidates(): string[] {
    const out: string[] = [];
    if (this.sc.thumb.length > 0) {
      out.push(this.sc.thumb);
    }
    if (this.sc.fanart.length > 0 && out.indexOf(this.sc.fanart) < 0) {
      out.push(this.sc.fanart);
    }
    return out;
  }

  private activeImage(): string {
    const list: string[] = this.horizontalCandidates();
    if (this.imgIdx >= 0 && this.imgIdx < list.length) {
      return list[this.imgIdx];
    }
    return '';
  }

  private codeLabel(): string {
    if (this.sc.number.length > 0) {
      return this.sc.number;
    }
    return this.sc.canonical_key !== undefined ? this.sc.canonical_key : '';
  }

  private metaLabel(): string {
    if (this.sc.actors.length > 0) {
      return this.sc.actors.slice(0, 2).join(' · ');
    }
    return this.sc.title;
  }

  private displayTitle(): string {
    return this.sc.chapter_title.length > 0 ? this.sc.chapter_title : this.fallbackTitle;
  }

  build() {
    Column({ space: 9 }) {
      // 16:9 横版章节关键帧 + ▶ MM:SS 直跳触发区（不回退竖海报）
      Stack({ alignContent: Alignment.BottomStart }) {
        if (this.activeImage().length > 0) {
          Image(Store.I.img(this.activeImage()))
            .width('100%')
            .aspectRatio(16 / 9)
            .objectFit(ImageFit.Cover)
            .borderRadius(11)
            .backgroundColor(Theme.CARD_HI)
            .onError(() => {
              this.imgIdx = this.imgIdx + 1;
            })

          Column()
            .width('100%')
            .height('100%')
            .borderRadius(11)
            .linearGradient({
              angle: 180,
              colors: [[Color.Transparent, 0.35], [Theme.BG, 1.0]]
            })
            .hitTestBehavior(HitTestMode.None)
        } else {
          Column({ space: 6 }) {
            Text(this.displayTitle())
              .fontSize(14)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .width('100%')
            if (this.sc.quote_text.length > 0) {
              Text(`「${this.sc.quote_text}」`)
                .fontSize(12)
                .fontColor(Theme.TEXT_DIM)
                .lineHeight(17)
                .maxLines(2)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .width('100%')
            }
          }
          .width('100%')
          .height('100%')
          .padding({ left: 14, right: 14, top: 14, bottom: 44 })
          .justifyContent(FlexAlign.Center)
          .alignItems(HorizontalAlign.Start)
          .borderRadius(11)
          .linearGradient({
            angle: 135,
            colors: [[Theme.CARD_HI, 0], [Theme.CARD, 1]]
          })
        }

        Row({ space: 6 }) {
          Row({ space: 4 }) {
            Text(`▶ ${formatMs(this.sc.start_ms)}`)
              .fontSize(11)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.ON_ACCENT)
              .fontFeature('"tnum" 1')
          }
          .padding({ left: 9, right: 9, top: 4, bottom: 4 })
          .backgroundColor(Theme.ACCENT)
          .borderRadius(10)

          Text(this.sc.kind === 'nsfw' ? '高能幕' : '剧情幕')
            .fontSize(10)
            .fontColor(Theme.TEXT)
            .padding({ left: 7, right: 7, top: 3.5, bottom: 3.5 })
            .backgroundColor(Theme.CARD)
            .borderRadius(8)

          Blank()
          Text(this.jumping ? '定位中…' : '点图直跳该幕')
            .fontSize(10)
            .fontColor(Theme.TEXT_DIM)
            .padding({ left: 7, right: 7, top: 3.5, bottom: 3.5 })
            .backgroundColor(Theme.CARD)
            .borderRadius(8)
        }
        .width('100%')
        .padding({ left: 10, right: 10, bottom: 10 })
        .alignItems(VerticalAlign.Center)
      }
      .width('100%')
      .aspectRatio(16 / 9)
      .borderRadius(11)
      .clip(true)
      .onClick(() => {
        this.onJump();
      })

      // 章节标题 + 台词 + 桥段细节
      Column({ space: 5 }) {
        Text(this.displayTitle())
          .fontSize(14.5)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')

        if (this.sc.quote_text.length > 0) {
          Row({ space: 7 }) {
            Column()
              .width(2.5)
              .height(22)
              .borderRadius(2)
              .backgroundColor(Theme.ACCENT)
            Text(`「${this.sc.quote_text}」`)
              .fontSize(12.5)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.TEXT)
              .maxLines(2)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
          }
          .width('100%')
          .padding({ left: 8, right: 8, top: 5, bottom: 5 })
          .backgroundColor(Theme.accentAlpha(0.11))
          .borderRadius(8)
        }

        if (this.sc.detail.length > 0) {
          Text(this.sc.detail)
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
            .lineHeight(18)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)

      // 底部出处影片条：点右侧进影片详情（不带时间戳直跳）
      Row({ space: 8 }) {
        Text(this.codeLabel())
          .fontSize(11)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.ACCENT_INK)
          .fontFeature('"tnum" 1')
        Text(this.metaLabel())
          .fontSize(11)
          .fontColor(Theme.TEXT_FAINT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)
        Text('影片详情 ›')
          .fontSize(11)
          .fontColor(Theme.TEXT_DIM)
          .padding({ left: 8, right: 8, top: 4, bottom: 4 })
          .backgroundColor(Theme.CARD_HI)
          .borderRadius(8)
          .onClick(() => {
            this.onOpenDetail();
          })
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)
    }
    .width('100%')
    .padding(11)
    .backgroundColor(Theme.CARD)
    .borderRadius(14)
    .border({ width: 0.6, color: Theme.inkAlpha(0.18) })
  }
}

/**
 * AI 剧情桥段浏览页（有机生长横版卡片墙）：
 *  - 带 tagId 进来：直接展示该桥段对应的片段与关联影片；
 *  - 不带 tagId 进来（「全部桥段」）：仅展示已命中桥段的单层 2 列横版图片卡，返回列表保留滚动位置。
 */
@Entry
@Component
struct PlotTagPage {
  @State tagId: number = 0;
  @State tagName: string = '全部剧情桥段';
  @State tags: PlotTagItem[] = [];
  @State scenes: PlotTagSceneItem[] = [];
  @State items: MediaItem[] = [];
  @State detailTab: string = 'scenes'; // 'scenes' | 'movies'
  @State loading: boolean = true;
  @State wallTick: number = 0;
  @State jumpingKey: string = '';
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('amaneCols') cols: number = 3;
  private wallTimer: number = -1;
  private wallScroller: Scroller = new Scroller();
  private alive: boolean = true;
  private loadSeq: number = 0;
  private jumpSeq: number = 0;

  aboutToAppear(): void {
    this.alive = true;
    setPageFullScreen(getContext(this), true);
    const p = router.getParams() as PlotTagPageParams;
    if (p !== undefined && p !== null) {
      if (p.tagId !== undefined && Number(p.tagId) > 0) {
        this.tagId = Number(p.tagId);
      }
      if (p.tagName !== undefined && p.tagName.length > 0) {
        this.tagName = p.tagName;
      }
    }
    this.load();
    if (this.wallTimer < 0) {
      this.wallTimer = setInterval(() => {
        if (this.tagId === 0) {
          this.wallTick = this.wallTick + 1;
        }
      }, 4000);
    }
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.loadSeq = this.loadSeq + 1;
    this.jumpSeq = this.jumpSeq + 1;
    if (this.wallTimer >= 0) {
      clearInterval(this.wallTimer);
      this.wallTimer = -1;
    }
  }

  onPageHide(): void {
    this.jumpSeq++;
    this.jumpingKey = '';
  }

  onBackPress(): boolean {
    if (this.tagId > 0 && this.tags.length > 0) {
      this.backToWall();
      return true;
    }
    return false;
  }

  private backToWall(): void {
    this.loadSeq = this.loadSeq + 1;
    this.jumpSeq = this.jumpSeq + 1;
    this.jumpingKey = '';
    this.loading = false;
    this.tagId = 0;
    this.tagName = '全部剧情桥段';
    this.items = [];
    this.scenes = [];
  }

  private sceneKey(sc: PlotTagSceneItem): string {
    return `${sc.metadata_id}-${sc.chapter_idx}-${sc.start_ms}`;
  }

  private async load(): Promise<void> {
    const seq: number = this.loadSeq + 1;
    this.loadSeq = seq;
    const reqTagId: number = this.tagId;
    const session: AccountSession = Store.I.captureSession();
    this.loading = true;
    try {
      if (reqTagId > 0) {
        const res: PlotTagMediaResp = await fetchPlotTagMedia(reqTagId, 1, 60);
        if (!this.alive || seq !== this.loadSeq || reqTagId !== this.tagId || !Store.I.isSessionCurrent(session)) {
          return;
        }
        this.items = res.items;
        this.scenes = Array.isArray(res.scenes) ? res.scenes : [];
        this.detailTab = this.scenes.length > 0 ? 'scenes' : 'movies';
        if (res.tag !== undefined && res.tag.name.length > 0) {
          this.tagName = res.tag.name;
        }
      } else {
        // 仅展示随剧情拆解自然命中/生成的桥段（featured=true -> count > 0）
        const list: PlotTagItem[] = await fetchPlotTags(true, 120, '');
        if (!this.alive || seq !== this.loadSeq || this.tagId !== 0 || !Store.I.isSessionCurrent(session)) {
          return;
        }
        const active: PlotTagItem[] = [];
        for (let i = 0; i < list.length; i++) {
          if (plotTagDisplayCount(list[i]) > 0) {
            active.push(list[i]);
          }
        }
        this.tags = active;
      }
    } catch (e) {
      if (!this.alive || seq !== this.loadSeq || reqTagId !== this.tagId || !Store.I.isSessionCurrent(session)) {
        return;
      }
      if (reqTagId > 0) {
        this.items = [];
        this.scenes = [];
      }
    }
    if (this.alive && seq === this.loadSeq && reqTagId === this.tagId && Store.I.isSessionCurrent(session)) {
      this.loading = false;
    }
  }

  private async jumpScene(sc: PlotTagSceneItem): Promise<void> {
    if (sc.metadata_id <= 0) {
      return;
    }
    const seq: number = this.jumpSeq + 1;
    this.jumpSeq = seq;
    const session: AccountSession = Store.I.captureSession();
    const reqTagId: number = this.tagId;
    const key: string = this.sceneKey(sc);
    this.jumpingKey = key;

    let fileKey: string = '';
    try {
      const target: ChapterTargetResp = await fetchChapterTarget(sc.metadata_id);
      fileKey = target.file_key !== undefined ? target.file_key.trim() : '';
    } catch (e) {
      fileKey = '';
    }

    if (!this.alive || seq !== this.jumpSeq || this.tagId !== reqTagId ||
      !Store.I.isSessionCurrent(session)) {
      return;
    }
    this.jumpingKey = '';

    if (fileKey.length > 0) {
      const dp: DetailParams = {
        id: sc.metadata_id,
        autoplay: true,
        position: Math.max(0, sc.start_ms / 1000),
        fileKey: fileKey
      };
      router.pushUrl({ url: 'pages/DetailPage', params: dp });
      return;
    }
    promptAction.showToast({ message: '版本待选，已进入作品详情', duration: 2200 });
    const fallbackDp: DetailParams = { id: sc.metadata_id };
    router.pushUrl({ url: 'pages/DetailPage', params: fallbackDp });
  }

  private openDetail(mid: number): void {
    this.jumpSeq = this.jumpSeq + 1;
    this.jumpingKey = '';
    const dp: DetailParams = { id: mid };
    router.pushUrl({ url: 'pages/DetailPage', params: dp });
  }

  private pickTag(t: PlotTagItem): void {
    this.jumpSeq = this.jumpSeq + 1;
    this.jumpingKey = '';
    this.tagId = t.id;
    this.tagName = t.name;
    this.items = [];
    this.scenes = [];
    this.load();
  }

  build() {
    Column() {
      Row({ space: 10 }) {
        GlassBack({
          scrim: true,
          onTap: () => {
            if (this.tagId > 0 && this.tags.length > 0) {
              this.backToWall();
            } else {
              router.back();
            }
          }
        })
        PageTitle({ text: this.tagName, fs: 18 })
        Blank()
        if (!this.loading && this.tagId === 0 && this.tags.length > 0) {
          Text(`共 ${this.tags.length} 类`)
            .fontSize(11)
            .fontColor(Theme.ACCENT_INK)
            .padding({ left: 9, right: 9, top: 4, bottom: 4 })
            .backgroundColor(Theme.accentAlpha(0.16))
            .border({ width: 0.5, color: Theme.inkAlpha(0.32) })
            .borderRadius(11)
        } else if (!this.loading && this.tagId > 0 && (this.scenes.length > 0 || this.items.length > 0)) {
          Text(this.scenes.length > 0 ? `${this.scenes.length} 幕 · ${this.items.length} 部` : `${this.items.length} 部`)
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
            .fontFeature('"tnum" 1')
        }
      }
      .width('100%')
      .padding({ left: 14, right: 14, top: this.topInset + 8, bottom: 10 })
      .alignItems(VerticalAlign.Center)

      Stack({ alignContent: Alignment.TopStart }) {
        // 列表层常驻以在 列表 → 片段/影片 → 返回列表 时严格保留滚动位置
        if (this.tags.length > 0) {
          Scroll(this.wallScroller) {
            Column({ space: 12 }) {
              Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.SpaceBetween }) {
                ForEach(this.tags, (t: PlotTagItem, idx: number) => {
                  TropePosterCard({
                    title: t.name,
                    count: plotTagDisplayCount(t),
                    quote: t.hook_quote !== undefined ? t.hook_quote : '',
                    covers: t.covers !== undefined ? t.covers : [],
                    fallbackCover: t.cover !== undefined ? t.cover : '',
                    tick: this.wallTick,
                    stagger: idx,
                    onTap: () => {
                      this.pickTag(t);
                    }
                  })
                }, (t: PlotTagItem) => `ptcard-${t.id}`)
              }
              .width('100%')
            }
            .width('100%')
            .padding({ left: 14, right: 14, top: 4, bottom: 36 })
          }
          .width('100%')
          .height('100%')
          .scrollBar(BarState.Off)
          .visibility(this.tagId === 0 ? Visibility.Visible : Visibility.None)
        } else if (this.tagId === 0 && !this.loading) {
          Column({ space: 8 }) {
            Text('暂未生成剧情桥段')
              .fontSize(13.5)
              .fontColor(Theme.TEXT_DIM)
            Text('随着影片剧情拆解推进，桥段墙会自动生长')
              .fontSize(11)
              .fontColor(Theme.TEXT_FAINT)
              .textAlign(TextAlign.Center)
          }
          .width('100%')
          .height('100%')
          .padding({ top: 56, bottom: 24, left: 20, right: 20 })
        }

        if (this.tagId > 0 && !this.loading) {
          Column() {
            if (this.scenes.length === 0 && this.items.length === 0) {
              Column({ space: 8 }) {
                Text('该桥段下暂时没有已完成拆解的片段')
                  .fontSize(13)
                  .fontColor(Theme.TEXT_DIM)
              }
              .width('100%')
              .layoutWeight(1)
              .justifyContent(FlexAlign.Center)
            } else {
              // 桥段详情双视图切换：默认展示对应「桥段片段」（直跳该幕播放 + 台词上下文），次选查看「关联影片」
              Row({ space: 8 }) {
                Text(`桥段片段 ${this.scenes.length}`)
                  .fontSize(12)
                  .fontWeight(this.detailTab === 'scenes' ? FontWeight.Bold : FontWeight.Medium)
                  .fontColor(this.detailTab === 'scenes' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                  .backgroundColor(this.detailTab === 'scenes' ? Theme.ACCENT : Theme.CARD_HI)
                  .borderRadius(14)
                  .onClick(() => {
                    this.detailTab = 'scenes';
                  })

                Text(`关联影片 ${this.items.length}`)
                  .fontSize(12)
                  .fontWeight(this.detailTab === 'movies' ? FontWeight.Bold : FontWeight.Medium)
                  .fontColor(this.detailTab === 'movies' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                  .backgroundColor(this.detailTab === 'movies' ? Theme.ACCENT : Theme.CARD_HI)
                  .borderRadius(14)
                  .onClick(() => {
                    this.detailTab = 'movies';
                  })
                Blank()
              }
              .width('100%')
              .padding({ left: 14, right: 14, bottom: 8 })

              if (this.detailTab === 'scenes' && this.scenes.length > 0) {
                Scroll() {
                  Column({ space: 12 }) {
                    ForEach(this.scenes, (sc: PlotTagSceneItem) => {
                      SceneMomentCard({
                        sc: sc,
                        fallbackTitle: this.tagName,
                        jumping: this.jumpingKey === this.sceneKey(sc),
                        onJump: () => {
                          this.jumpScene(sc);
                        },
                        onOpenDetail: () => {
                          this.openDetail(sc.metadata_id);
                        }
                      })
                    }, (sc: PlotTagSceneItem) => `ptsc-${sc.metadata_id}-${sc.chapter_idx}-${sc.start_ms}`)
                  }
                  .width('100%')
                  .padding({ left: 14, right: 14, top: 4, bottom: 32 })
                }
                .layoutWeight(1)
                .align(Alignment.Top)
                .scrollBar(BarState.Off)
              } else {
                Scroll() {
                  Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.Start }) {
                    ForEach(this.items, (it: MediaItem) => {
                      Column() {
                        PosterCard({
                          item: it,
                          cardWidth: 106,
                          showTitle: true,
                          onTap: () => {
                            this.openDetail(it.id);
                          }
                        })
                      }
                      .margin({ right: 8, bottom: 12 })
                    }, (it: MediaItem) => `ptm-${it.id}`)
                  }
                  .width('100%')
                  .padding({ left: 14, right: 6, top: 6, bottom: 32 })
                }
                .layoutWeight(1)
                .align(Alignment.Top)
                .scrollBar(BarState.Off)
              }
            }
          }
          .width('100%')
          .height('100%')
          .backgroundColor(Theme.BG)
        }

        if (this.loading) {
          Column() {
            LoadingProgress().width(28).height(28).color(Theme.ACCENT)
          }
          .width('100%')
          .height('100%')
          .backgroundColor(Theme.BG)
          .justifyContent(FlexAlign.Center)
        }
      }
      .width('100%')
      .layoutWeight(1)
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
