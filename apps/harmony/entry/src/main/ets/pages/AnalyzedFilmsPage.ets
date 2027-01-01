import { router } from '@kit.ArkUI';
import { setPageFullScreen } from '../common/PageFullscreen';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { DetailParams } from '../common/Types';
import {
  AnalyzedFilmItem, AnalyzedFilmsResp, PlotTagItem, PlotTagPageParams, StoryModeParams,
  StoryStartResult, fetchAnalyzedFilmsEx, fetchPlotTags, startStoryWritingInPlace
} from '../common/ChaptersApi';
import { GlassBack, PageTitle } from '../view/GlassKit';

const PAGE_SIZE: number = 36;
const PREF_LAST_STORY_ID: string = 'story_last_read_id';
const PREF_LAST_STORY_TITLE: string = 'story_last_read_title';
const PREF_LAST_STORY_NUM: string = 'story_last_read_num';
const PREF_LAST_STORY_COVER: string = 'story_last_read_cover';

interface SortChip {
  key: string;
  label: string;
}

const BOOK_SORTS: SortChip[] = [
  { key: 'recent', label: '最近更新' },
  { key: 'chapters', label: '章节最多' },
  { key: 'random', label: '随机漫步' }
];

const UNWRITTEN_MOODS: SortChip[] = [
  { key: '', label: '全部' },
  { key: 'dialogue', label: '台词丰富' },
  { key: 'long', label: '长篇剧情' },
  { key: 'recent', label: '最近拆解' },
  { key: 'favorite', label: '我收藏的' }
];

/**
 * 故事书架 & 未成书选稿台（与 Web 端 Scheme B 暗金书腰风格对齐）：
 *  - 「书架」：已成书双列画册展架（暗金书腰、清晰书名与原片区分、宽松间距、案头续读条、排序）；
 *  - 「未成书」：选稿台（展示女优名单 + 章数 + AI 剧情简介 + 情绪筛选；点「执笔成书」原地启动写作，不打断选稿）。
 */
interface AnalyzedPageParams {
  initialStage?: string;
}

@Entry
@Component
struct AnalyzedFilmsPage {
  @State tab: string = 'books'; // 'tropes' | 'books' | 'unwritten'
  @State tropeList: PlotTagItem[] = [];
  @State tropeLoading: boolean = false;
  @State sort: string = 'recent';
  @State mood: string = '';
  @State items: AnalyzedFilmItem[] = [];
  @State total: number = 0;
  @State storyTotal: number = 0;
  @State unwrittenTotal: number = 0;
  @State loading: boolean = true;
  @State loadingMore: boolean = false;
  @State hasMore: boolean = false;
  @State query: string = '';
  @State writingIds: number[] = [];
  @State toastText: string = '';
  @State loadError: string = '';
  @State lastReadId: number = 0;
  @State lastReadTitle: string = '';
  @State lastReadNum: string = '';
  @State lastReadCover: string = '';
  @State lastReadVerified: boolean = false;
  @StorageProp('amaneTopInset') topInset: number = 30;
  private searchTimer: number = -1;
  private toastTimer: number = -1;
  private reqSeq: number = 0;
  private boundScope: string = '';

  private currentScopePrefix(): string {
    const uid: number = Store.I.me !== undefined ? Store.I.me.user_id : 0;
    const srv: string = Store.I.serverId.length > 0 ? Store.I.serverId : Store.I.user;
    if (uid <= 0 || srv.length === 0 || Store.I.token.trim().length === 0) {
      return '';
    }
    return `story_last_read_v2_${srv}_${uid}_`;
  }

  aboutToAppear(): void {
    setPageFullScreen(getContext(this), true);
    const p = router.getParams() as AnalyzedPageParams | undefined;
    if (p !== undefined && p !== null && p.initialStage === 'tropes') {
      this.tab = 'tropes';
    }
    this.boundScope = this.currentScopePrefix();
    this.loadLastRead();
    this.reload();
  }

  onPageShow(): void {
    const nextScope: string = this.currentScopePrefix();
    if (nextScope !== this.boundScope) {
      this.boundScope = nextScope;
      this.items = [];
      this.tropeList = [];
      this.total = 0;
      this.storyTotal = 0;
      this.unwrittenTotal = 0;
      this.writingIds = [];
      this.lastReadVerified = false;
      this.loadLastRead();
      this.reload();
    } else {
      this.loadLastRead();
    }
  }

  aboutToDisappear(): void {
    this.reqSeq++;
    if (this.searchTimer >= 0) {
      clearTimeout(this.searchTimer);
      this.searchTimer = -1;
    }
    if (this.toastTimer >= 0) {
      clearTimeout(this.toastTimer);
      this.toastTimer = -1;
    }
  }

  private loadLastRead(): void {
    const pfx: string = this.currentScopePrefix();
    if (pfx.length === 0) {
      this.lastReadId = 0;
      this.lastReadTitle = '';
      this.lastReadNum = '';
      this.lastReadCover = '';
      this.lastReadVerified = false;
      return;
    }
    const idStr: string = Store.I.prefString(`${pfx}id`, '');
    const idNum: number = Number(idStr);
    this.lastReadId = idNum > 0 ? idNum : 0;
    this.lastReadTitle = Store.I.prefString(`${pfx}title`, '');
    this.lastReadNum = Store.I.prefString(`${pfx}num`, '');
    this.lastReadCover = Store.I.prefString(`${pfx}cover`, '');
    if (this.lastReadId <= 0) {
      this.lastReadVerified = false;
    }
  }

  private rememberRead(af: AnalyzedFilmItem): void {
    const pfx: string = this.currentScopePrefix();
    if (pfx.length === 0) {
      return;
    }
    const mid: number = this.midOf(af);
    const title: string = this.bookTitleOf(af);
    const cov: string = af.poster.length > 0 ? af.poster : af.fanart;
    Store.I.prefSetString(`${pfx}id`, `${mid}`);
    Store.I.prefSetString(`${pfx}title`, title);
    Store.I.prefSetString(`${pfx}num`, af.number || '');
    Store.I.prefSetString(`${pfx}cover`, cov);
    this.lastReadId = mid;
    this.lastReadTitle = title;
    this.lastReadNum = af.number || '';
    this.lastReadCover = cov;
    this.lastReadVerified = mid > 0;
  }

  private midOf(af: AnalyzedFilmItem): number {
    return af.metadata_id > 0 ? af.metadata_id : (af.id !== undefined ? af.id : 0);
  }

  private bookTitleOf(af: AnalyzedFilmItem): string {
    const st: string = af.story_title !== undefined ? af.story_title.trim() : '';
    if (st.length > 0) {
      return st;
    }
    const t: string = af.title !== undefined ? af.title.trim() : '';
    if (t.length > 0) {
      return t;
    }
    return af.number || '未命名故事';
  }

  private originSubOf(af: AnalyzedFilmItem): string {
    const bt: string = this.bookTitleOf(af);
    const orig: string = af.title !== undefined ? af.title.trim() : '';
    if (orig.length > 0 && orig !== bt) {
      return af.number.length > 0 ? `${af.number} · ${orig}` : orig;
    }
    return af.number || '';
  }

  private actorsLineOf(af: AnalyzedFilmItem): string {
    if (af.actors !== undefined && Array.isArray(af.actors) && af.actors.length > 0) {
      return af.actors.slice(0, 3).join(' / ');
    }
    return '';
  }

  private isWriting(mid: number): boolean {
    return this.writingIds.indexOf(mid) >= 0;
  }

  private showToast(msg: string): void {
    this.toastText = msg;
    if (this.toastTimer >= 0) {
      clearTimeout(this.toastTimer);
    }
    this.toastTimer = setTimeout(() => {
      this.toastText = '';
      this.toastTimer = -1;
    }, 2600);
  }

  private async reload(): Promise<void> {
    // A sort/filter/tab action already includes the pending search value.
    if (this.searchTimer >= 0) {
      clearTimeout(this.searchTimer);
      this.searchTimer = -1;
    }
    // The new first page owns its own append slot. Stale finally blocks
    // must not release it once this page starts a second request.
    this.loadingMore = false;
    this.tropeLoading = false;
    this.hasMore = false;
    const seq: number = ++this.reqSeq;
    const scope: string = this.currentScopePrefix();
    const reqTab: string = this.tab;
    if (reqTab === 'tropes') {
      this.tropeLoading = true;
      this.loading = true;
      this.loadError = '';
      try {
        const list: PlotTagItem[] = await fetchPlotTags(true, 120, this.query.trim());
        if (seq !== this.reqSeq || scope !== this.currentScopePrefix()) {
          return;
        }
        this.tropeList = list;
      } catch (_e) {
        if (seq !== this.reqSeq || scope !== this.currentScopePrefix()) {
          return;
        }
        this.loadError = '加载剧情桥段失败，请检查网络连接后重试';
      }
      if (seq === this.reqSeq && scope === this.currentScopePrefix()) {
        this.tropeLoading = false;
        this.loading = false;
      }
      return;
    }
    this.loading = true;
    this.loadError = '';
    try {
      const res: AnalyzedFilmsResp = await fetchAnalyzedFilmsEx(
        PAGE_SIZE,
        0,
        this.query,
        reqTab,
        reqTab === 'books' ? this.sort : 'recent',
        reqTab === 'unwritten' ? this.mood : ''
      );
      if (seq !== this.reqSeq || scope !== this.currentScopePrefix()) {
        return;
      }
      this.items = res.items;
      this.total = res.total;
      if (res.story_total !== undefined) {
        this.storyTotal = res.story_total;
      } else if (reqTab === 'books') {
        this.storyTotal = res.total;
      }
      if (res.unwritten_total !== undefined) {
        this.unwrittenTotal = res.unwritten_total;
      } else if (reqTab === 'unwritten') {
        this.unwrittenTotal = res.total;
      }
      if (reqTab === 'books' && this.query.trim().length === 0 && this.lastReadId > 0) {
        let found: boolean = false;
        for (let i: number = 0; i < res.items.length; i++) {
          if (this.midOf(res.items[i]) === this.lastReadId) {
            found = true;
            break;
          }
        }
        this.lastReadVerified = found;
      }
      this.hasMore = res.items.length < res.total;
      this.loadError = '';
    } catch (_e) {
      if (seq !== this.reqSeq || scope !== this.currentScopePrefix()) {
        return;
      }
      this.loadError = '加载书架失败，请检查网络连接后重试';
      this.hasMore = false;
    }
    if (seq === this.reqSeq && scope === this.currentScopePrefix()) {
      this.loading = false;
    }
  }

  private async loadMore(): Promise<void> {
    if (this.tab === 'tropes' || this.searchTimer >= 0 || this.loading || this.loadingMore || !this.hasMore) {
      return;
    }
    const seq: number = this.reqSeq;
    const scope: string = this.currentScopePrefix();
    this.loadingMore = true;
    try {
      const res: AnalyzedFilmsResp = await fetchAnalyzedFilmsEx(
        PAGE_SIZE,
        this.items.length,
        this.query,
        this.tab,
        this.tab === 'books' ? this.sort : 'recent',
        this.tab === 'unwritten' ? this.mood : ''
      );
      if (seq !== this.reqSeq || scope !== this.currentScopePrefix()) {
        return;
      }
      if (res.items.length > 0) {
        this.items = this.items.concat(res.items);
      }
      this.total = res.total;
      this.hasMore = this.items.length < res.total && res.items.length > 0;
    } catch (_e) {
      if (seq === this.reqSeq && scope === this.currentScopePrefix()) {
        this.showToast('加载更多失败，请稍后重试');
      }
    }
    if (seq === this.reqSeq && scope === this.currentScopePrefix()) {
      this.loadingMore = false;
    }
  }

  private scheduleSearch(v: string): void {
    if (this.query === v) {
      return;
    }
    this.query = v;
    const seq: number = ++this.reqSeq;
    this.loadingMore = false;
    if (this.searchTimer >= 0) {
      clearTimeout(this.searchTimer);
    }
    this.searchTimer = setTimeout(() => {
      if (seq !== this.reqSeq) {
        return;
      }
      this.searchTimer = -1;
      this.reload();
    }, 320);
  }

  private openStory(af: AnalyzedFilmItem): void {
    this.rememberRead(af);
    const sp: StoryModeParams = {
      metaId: this.midOf(af),
      title: af.title,
      number: af.number,
      fanart: af.fanart,
      poster: af.poster
    };
    router.pushUrl({ url: 'pages/StoryModePage', params: sp });
  }

  private async startWriteInPlace(af: AnalyzedFilmItem): Promise<void> {
    const mid: number = this.midOf(af);
    if (mid <= 0 || this.isWriting(mid)) {
      return;
    }
    this.writingIds = this.writingIds.concat([mid]);
    const res: StoryStartResult = await startStoryWritingInPlace(mid, 'ultimate');
    if (res.ok) {
      this.showToast(res.alreadyReady
        ? `《${this.bookTitleOf(af)}》已成书，可切到书架阅读`
        : `已开始执笔《${af.number || af.title}》，写完后自动上架`);
    } else {
      const next: number[] = [];
      for (let i = 0; i < this.writingIds.length; i++) {
        if (this.writingIds[i] !== mid) {
          next.push(this.writingIds[i]);
        }
      }
      this.writingIds = next;
      this.showToast(res.error || '暂时无法启动执笔');
    }
  }

  @Builder
  BookCard(af: AnalyzedFilmItem) {
    Column({ space: 6 }) {
      Stack({ alignContent: Alignment.BottomStart }) {
        if (af.poster.length > 0 || af.fanart.length > 0) {
          Image(Store.I.img(af.poster.length > 0 ? af.poster : af.fanart))
            .width('100%')
            .aspectRatio(2 / 3)
            .objectFit(ImageFit.Cover)
            .borderRadius(12)
            .backgroundColor('#181321')
        } else {
          Column() {
            Text(this.bookTitleOf(af).slice(0, 1))
              .fontSize(26)
              .fontWeight(FontWeight.Bold)
              .fontColor('#66E6BC7B')
          }
          .width('100%')
          .aspectRatio(2 / 3)
          .borderRadius(12)
          .backgroundColor('#1A1525')
          .justifyContent(FlexAlign.Center)
        }

        // 左书脊微光边
        Column()
          .width(5)
          .height('100%')
          .linearGradient({
            angle: 90,
            colors: [['#55000000', 0.0], ['#26FFE8C2', 0.5], ['#00000000', 1.0]]
          })
          .borderRadius({ topLeft: 12, bottomLeft: 12 })

        // 右上角原片详情小入口
        Row() {
          Blank()
          Text('片')
            .fontSize(10)
            .fontWeight(FontWeight.Medium)
            .fontColor('#E6FFFFFF')
            .width(24)
            .height(24)
            .textAlign(TextAlign.Center)
            .backgroundColor('#88101018')
            .borderRadius(12)
            .border({ width: 0.6, color: '#33FFFFFF' })
            .margin({ top: 8, right: 8 })
            .onClick(() => {
              const dp: DetailParams = { id: this.midOf(af) };
              router.pushUrl({ url: 'pages/DetailPage', params: dp });
            })
        }
        .width('100%')
        .position({ x: 0, y: 0 })

        // 方案 B 暗金书腰：明确书名与章数，不加多余英文标签
        Column({ space: 3 }) {
          Row() {
            Text(af.chapter_count > 0 ? `${af.chapter_count} 幕` : '图文小说')
              .fontSize(9.5)
              .fontWeight(FontWeight.Medium)
              .fontColor('#E6BC7B')
              .fontFeature('"tnum" 1')
            Blank()
            if (af.number.length > 0) {
              Text(af.number)
                .fontSize(9)
                .fontColor('#A6FFFFFF')
                .fontFeature('"tnum" 1')
            }
          }
          .width('100%')

          Text(this.bookTitleOf(af))
            .fontSize(13.5)
            .fontWeight(FontWeight.Bold)
            .fontColor('#FAF6EE')
            .lineHeight(18)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }
        .width('100%')
        .padding({ left: 10, right: 10, top: 10, bottom: 10 })
        .margin({ bottom: 10 })
        .backgroundColor('#E616111F')
        .border({
          width: { top: 0.8, bottom: 0.8 },
          color: '#66E6BC7B'
        })
      }
      .width('100%')
      .borderRadius(12)
      .border({ width: 0.8, color: '#29E6BC7B' })
      .clip(true)
      .shadow({ radius: 14, color: '#66000000', offsetY: 6 })
      .onClick(() => {
        this.openStory(af);
      })

      // 书底原片信息（与书名清晰区分）
      if (this.originSubOf(af).length > 0) {
        Text(this.originSubOf(af))
          .fontSize(11)
          .fontColor(Theme.TEXT_DIM)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
          .padding({ left: 2, right: 2 })
      }
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }

  @Builder
  UnwrittenCard(af: AnalyzedFilmItem) {
    Row({ space: 12 }) {
      if (af.poster.length > 0 || af.fanart.length > 0) {
        Image(Store.I.img(af.poster.length > 0 ? af.poster : af.fanart))
          .width(68)
          .height(98)
          .objectFit(ImageFit.Cover)
          .borderRadius(10)
          .backgroundColor(Theme.BG_RAISED)
      } else {
        Column() {
          Text(af.number || '未命名')
            .fontSize(9.5)
            .fontColor(Theme.TEXT_FAINT)
        }
        .width(68)
        .height(98)
        .borderRadius(10)
        .backgroundColor(Theme.BG_RAISED)
        .justifyContent(FlexAlign.Center)
      }

      Column({ space: 5 }) {
        Row({ space: 6 }) {
          Text(af.number || '影片')
            .fontSize(12.5)
            .fontWeight(FontWeight.Bold)
            .fontColor('#E6BC7B')
            .fontFeature('"tnum" 1')
          Text(`${af.chapter_count} 章已拆解`)
            .fontSize(10.5)
            .fontColor('#9EF0C8')
            .padding({ left: 7, right: 7, top: 2, bottom: 2 })
            .backgroundColor('#1E34D399')
            .borderRadius(6)
        }
        .width('100%')

        Text(af.title.length > 0 ? af.title : af.number)
          .fontSize(13)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')

        if (this.actorsLineOf(af).length > 0) {
          Text(`主演：${this.actorsLineOf(af)}`)
            .fontSize(11)
            .fontColor(Theme.ACCENT_INK)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }

        if (af.summary.length > 0) {
          Text(af.summary)
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .lineHeight(17)
            .maxLines(3)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }

        Row({ space: 8 }) {
          Text(this.isWriting(this.midOf(af)) ? '执笔写作中…' : '执笔成书')
            .fontSize(12)
            .fontWeight(FontWeight.Medium)
            .fontColor(this.isWriting(this.midOf(af)) ? '#E6BC7B' : '#16111F')
            .padding({ left: 12, right: 12, top: 6, bottom: 6 })
            .backgroundColor(this.isWriting(this.midOf(af)) ? '#2CE6BC7B' : '#E6BC7B')
            .borderRadius(10)
            .onClick(() => {
              this.startWriteInPlace(af);
            })

          Text('看原片 ›')
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .padding({ left: 8, right: 8, top: 6, bottom: 6 })
            .onClick(() => {
              const dp: DetailParams = { id: this.midOf(af) };
              router.pushUrl({ url: 'pages/DetailPage', params: dp });
            })
        }
        .width('100%')
        .margin({ top: 2 })
      }
      .alignItems(HorizontalAlign.Start)
      .layoutWeight(1)
    }
    .width('100%')
    .padding(12)
    .backgroundColor(Theme.CARD)
    .borderRadius(14)
    .border({ width: 0.75, color: Theme.STROKE })
    .alignItems(VerticalAlign.Top)
  }

  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      Column() {
        // 顶栏
        Row({ space: 10 }) {
          GlassBack({
            scrim: true,
            onTap: () => { router.back(); }
          })
          PageTitle({ text: '故事书架', fs: 18 })
          Blank()
          Row({ space: 2 }) {
            Text('剧情桥段')
              .fontSize(11.5)
              .fontWeight(this.tab === 'tropes' ? FontWeight.Bold : FontWeight.Normal)
              .fontColor(this.tab === 'tropes' ? '#16111F' : Theme.TEXT_DIM)
              .padding({ left: 9, right: 9, top: 6, bottom: 6 })
              .backgroundColor(this.tab === 'tropes' ? '#E6BC7B' : Color.Transparent)
              .borderRadius(10)
              .onClick(() => {
                if (this.tab !== 'tropes') {
                  this.tab = 'tropes';
                  this.reload();
                }
              })
            Text(`书架 ${this.storyTotal > 0 ? this.storyTotal : ''}`)
              .fontSize(11.5)
              .fontWeight(this.tab === 'books' ? FontWeight.Bold : FontWeight.Normal)
              .fontColor(this.tab === 'books' ? '#16111F' : Theme.TEXT_DIM)
              .padding({ left: 9, right: 9, top: 6, bottom: 6 })
              .backgroundColor(this.tab === 'books' ? '#E6BC7B' : Color.Transparent)
              .borderRadius(10)
              .onClick(() => {
                if (this.tab !== 'books') {
                  this.tab = 'books';
                  this.reload();
                }
              })
            Text(`未成书 ${this.unwrittenTotal > 0 ? this.unwrittenTotal : ''}`)
              .fontSize(11.5)
              .fontWeight(this.tab === 'unwritten' ? FontWeight.Bold : FontWeight.Normal)
              .fontColor(this.tab === 'unwritten' ? '#16111F' : Theme.TEXT_DIM)
              .padding({ left: 9, right: 9, top: 6, bottom: 6 })
              .backgroundColor(this.tab === 'unwritten' ? '#E6BC7B' : Color.Transparent)
              .borderRadius(10)
              .onClick(() => {
                if (this.tab !== 'unwritten') {
                  this.tab = 'unwritten';
                  this.reload();
                }
              })
          }
          .padding(3)
          .backgroundColor(Theme.CARD)
          .borderRadius(12)
          .border({ width: 0.75, color: Theme.STROKE })
        }
        .width('100%')
        .padding({ left: 14, right: 14, top: this.topInset + 8, bottom: 8 })
        .alignItems(VerticalAlign.Center)

        // 案头继续阅读条（仅书架页、且当前账号已核验可见时显示）
        if (this.tab === 'books' && this.lastReadVerified && this.lastReadId > 0 && this.lastReadTitle.length > 0) {
          Row({ space: 10 }) {
            if (this.lastReadCover.length > 0) {
              Image(Store.I.img(this.lastReadCover))
                .width(34)
                .height(48)
                .objectFit(ImageFit.Cover)
                .borderRadius(6)
            }
            Column({ space: 2 }) {
              Text('案头续读')
                .fontSize(10.5)
                .fontColor('#E6BC7B')
              Text(this.lastReadTitle)
                .fontSize(13)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.TEXT)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
            }
            .layoutWeight(1)
            .alignItems(HorizontalAlign.Start)

            Text('继续读 ›')
              .fontSize(12)
              .fontWeight(FontWeight.Medium)
              .fontColor('#E6BC7B')
          }
          .width('100%')
          .padding({ left: 12, right: 14, top: 8, bottom: 8 })
          .margin({ left: 14, right: 14, bottom: 8 })
          .backgroundColor('#1AE6BC7B')
          .borderRadius(12)
          .border({ width: 0.75, color: '#44E6BC7B' })
          .onClick(() => {
            const sp: StoryModeParams = {
              metaId: this.lastReadId,
              title: this.lastReadTitle,
              number: this.lastReadNum,
              fanart: this.lastReadCover,
              poster: this.lastReadCover
            };
            router.pushUrl({ url: 'pages/StoryModePage', params: sp });
          })
        }

        // 搜索 + 排序/选稿情绪条
        Column({ space: 8 }) {
          TextInput({ text: this.query, placeholder: this.tab === 'books' ? '搜书名、番号或剧情…' : '搜未成书影片、演员或简介…' })
            .fontSize(13)
            .fontColor(Theme.TEXT)
            .placeholderColor(Theme.TEXT_FAINT)
            .backgroundColor(Theme.CARD)
            .borderRadius(12)
            .height(38)
            .padding({ left: 12, right: 12 })
            .width('100%')
            .onChange((v: string) => {
              this.scheduleSearch(v);
            })

          Scroll() {
            Row({ space: 8 }) {
              if (this.tab === 'books') {
                ForEach(BOOK_SORTS, (s: SortChip) => {
                  Text(s.label)
                    .fontSize(12)
                    .fontWeight(this.sort === s.key ? FontWeight.Medium : FontWeight.Normal)
                    .fontColor(this.sort === s.key ? '#E6BC7B' : Theme.TEXT_DIM)
                    .padding({ left: 11, right: 11, top: 5, bottom: 5 })
                    .backgroundColor(this.sort === s.key ? '#24E6BC7B' : Theme.CARD)
                    .borderRadius(10)
                    .onClick(() => {
                      if (this.sort !== s.key) {
                        this.sort = s.key;
                        this.reload();
                      }
                    })
                }, (s: SortChip) => `bs-${s.key}`)
              } else {
                ForEach(UNWRITTEN_MOODS, (m: SortChip) => {
                  Text(m.label)
                    .fontSize(12)
                    .fontWeight(this.mood === m.key ? FontWeight.Medium : FontWeight.Normal)
                    .fontColor(this.mood === m.key ? '#E6BC7B' : Theme.TEXT_DIM)
                    .padding({ left: 11, right: 11, top: 5, bottom: 5 })
                    .backgroundColor(this.mood === m.key ? '#24E6BC7B' : Theme.CARD)
                    .borderRadius(10)
                    .onClick(() => {
                      if (this.mood !== m.key) {
                        this.mood = m.key;
                        this.reload();
                      }
                    })
                }, (m: SortChip) => `um-${m.key}`)
              }
            }
          }
          .scrollable(ScrollDirection.Horizontal)
          .scrollBar(BarState.Off)
          .width('100%')
        }
        .width('100%')
        .padding({ left: 14, right: 14, bottom: 10 })

        if (this.loading) {
          Column() {
            LoadingProgress().width(28).height(28).color('#E6BC7B')
          }
          .width('100%')
          .layoutWeight(1)
          .justifyContent(FlexAlign.Center)
        } else if (this.loadError.length > 0) {
          Column({ space: 10 }) {
            Text(this.loadError)
              .fontSize(13.5)
              .fontColor(Theme.TEXT_DIM)
            Text('重新加载')
              .fontSize(12.5)
              .fontColor('#E6BC7B')
              .padding({ left: 14, right: 14, top: 6, bottom: 6 })
              .borderRadius(14)
              .border({ width: 0.75, color: '#55E6BC7B' })
              .onClick(() => {
                this.reload();
              })
          }
          .width('100%')
          .layoutWeight(1)
          .justifyContent(FlexAlign.Center)
        } else if (this.tab === 'tropes') {
          if (this.tropeList.length === 0) {
            Column({ space: 6 }) {
              Text('暂无已拆解的剧情桥段')
                .fontSize(13.5)
                .fontColor(Theme.TEXT_DIM)
            }
            .width('100%')
            .layoutWeight(1)
            .justifyContent(FlexAlign.Center)
          } else {
            Grid() {
              ForEach(this.tropeList, (pt: PlotTagItem) => {
                GridItem() {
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
                      Column().width('100%').height('100%').backgroundColor(Theme.CARD_HI)
                    }
                    Column()
                      .width('100%')
                      .height('100%')
                      .linearGradient({
                        angle: 180,
                        colors: [['#00000000', 0.25], ['#E60B0B10', 1.0]]
                      })
                    Column({ space: 3 }) {
                      Row({ space: 4 }) {
                        Text(`# ${pt.name}`)
                          .fontSize(13)
                          .fontWeight(FontWeight.Bold)
                          .fontColor('#FFFFFF')
                          .maxLines(1)
                          .layoutWeight(1)
                        Text(`${pt.count || 0} 部`)
                          .fontSize(9.5)
                          .fontColor('#E6BC7B')
                      }
                      .width('100%')
                      if (pt.hook_quote !== undefined && pt.hook_quote.length > 0) {
                        Text(`“${pt.hook_quote}”`)
                          .fontSize(10)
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
                  .width('100%')
                  .height(112)
                  .borderRadius(12)
                  .clip(true)
                  .border({ width: 0.65, color: '#26FFFFFF' })
                  .onClick(() => {
                    const pp: PlotTagPageParams = { tagId: pt.id, tagName: pt.name };
                    router.pushUrl({ url: 'pages/PlotTagPage', params: pp });
                  })
                }
              }, (pt: PlotTagItem) => `st-pt-${pt.id}`)
            }
            .columnsTemplate('1fr 1fr')
            .columnsGap(12)
            .rowsGap(12)
            .padding({ left: 14, right: 14, top: 4, bottom: 28 })
            .width('100%')
            .layoutWeight(1)
          }
        } else if (this.items.length === 0) {
          Column({ space: 6 }) {
            Text(this.tab === 'books' ? '书架上还没有已成书的轻小说' : '没有符合条件的未成书影片')
              .fontSize(13.5)
              .fontColor(Theme.TEXT_DIM)
            if (this.tab === 'books' && this.unwrittenTotal > 0) {
              Text(`去「未成书」挑一本执笔 (${this.unwrittenTotal} 部可选) ›`)
                .fontSize(12.5)
                .fontColor('#E6BC7B')
                .margin({ top: 4 })
                .onClick(() => {
                  this.tab = 'unwritten';
                  this.reload();
                })
            }
          }
          .width('100%')
          .layoutWeight(1)
          .justifyContent(FlexAlign.Center)
        } else if (this.tab === 'books') {
          Grid() {
            ForEach(this.items, (af: AnalyzedFilmItem) => {
              GridItem() {
                this.BookCard(af)
              }
            }, (af: AnalyzedFilmItem) => `bk-${this.midOf(af)}-${af.chapter_count}`)

            GridItem() {
              Row() {
                if (this.loadingMore) {
                  LoadingProgress().width(18).height(18).color('#E6BC7B')
                  Text('加载更多…').fontSize(11).fontColor(Theme.TEXT_FAINT).margin({ left: 6 })
                } else if (!this.hasMore) {
                  Text(`书架共 ${this.items.length} 册`).fontSize(11).fontColor(Theme.TEXT_FAINT)
                }
              }
              .width('100%')
              .justifyContent(FlexAlign.Center)
              .padding({ top: 10, bottom: 28 })
            }
            .columnStart(0)
            .columnEnd(1)
          }
          .columnsTemplate('1fr 1fr')
          .columnsGap(16)
          .rowsGap(20)
          .padding({ left: 16, right: 16, top: 4 })
          .width('100%')
          .layoutWeight(1)
          .scrollBar(BarState.Off)
          .onReachEnd(() => {
            this.loadMore();
          })
        } else {
          List({ space: 10 }) {
            ForEach(this.items, (af: AnalyzedFilmItem) => {
              ListItem() {
                this.UnwrittenCard(af)
              }
            }, (af: AnalyzedFilmItem) => `uw-${this.midOf(af)}-${this.isWriting(this.midOf(af)) ? 1 : 0}`)

            ListItem() {
              Row() {
                if (this.loadingMore) {
                  LoadingProgress().width(18).height(18).color('#E6BC7B')
                  Text('加载更多…').fontSize(11).fontColor(Theme.TEXT_FAINT).margin({ left: 6 })
                } else if (!this.hasMore) {
                  Text(`共 ${this.items.length} 部待选稿`).fontSize(11).fontColor(Theme.TEXT_FAINT)
                }
              }
              .width('100%')
              .justifyContent(FlexAlign.Center)
              .padding({ top: 10, bottom: 28 })
            }
          }
          .width('100%')
          .layoutWeight(1)
          .padding({ left: 14, right: 14 })
          .scrollBar(BarState.Off)
          .onReachEnd(() => {
            this.loadMore();
          })
        }
      }
      .width('100%')
      .height('100%')

      if (this.toastText.length > 0) {
        Text(this.toastText)
          .fontSize(12.5)
          .fontColor('#FFFFFF')
          .padding({ left: 16, right: 16, top: 9, bottom: 9 })
          .backgroundColor('#E6161420')
          .borderRadius(Theme.R_PILL)
          .border({ width: 0.75, color: '#44E6BC7B' })
          .margin({ bottom: 28 })
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
