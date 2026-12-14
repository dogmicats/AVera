import { BusinessError } from '@kit.BasicServicesKit';
import { setPageFullScreen } from '../common/PageFullscreen';
import { router } from '@kit.ArkUI';
import { httpDelete, httpGet, httpPost } from '../common/Http';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { TimerBag } from '../common/TimerBag';
import { DetailParams } from '../common/Types';
import { GlassGlyph, PageTitle, GlassBack} from '../view/GlassKit';
import { SettingsAmbientGlow } from '../view/SettingsKit';

/**
 * 「归档」管理（self 线专属，`ENABLE_OK` 关掉就不注册入口）。
 *
 * 标「归档」的语义是「网盘留着，本地那份可以清掉」。之前只有详情页一个按钮，
 * 看不见全貌 —— 谁标了、谁已经清完、谁因为还在收藏里被 worker 跳过。
 * 这一页就是那个总账：
 *   * 单击 → 那部片的详情页
 *   * 左滑 → 取消「归档」（只动台账，不碰任何文件）
 *   * 长按 → 已清理的重新排队（等下一轮 worker 再清一次）
 *   * 工具条 → 重新排队全部已清理 / 取消全部
 *
 * 读写的都是私有扩展 ok_rating 的 `/api/user/ok*`。**这里不发删除指令** ——
 * 真正删本地副本的是 NAS 宿主上的 ok_worker（每天 12:00 一轮），
 * 本页只改状态位，避免客户端越过 worker 的体检直接删目录。
 *
 * 这一页**不进发布版**：public 通道 `ENABLE_OK=false`，扩展本身也不打包。
 */
interface OkItem {
  metadata_id: number;
  created_at: string;
  cleaned: boolean;
  cleaned_at?: string;
  favorite: boolean;
  number?: string;
  title?: string;
  poster?: string;
}

interface OkCounts {
  total: number;
  pending: number;
  cleaned: number;
  skip_favorite: number;
}

interface OkListResp {
  items: OkItem[];
  counts: OkCounts;
}

/** 归档作业（服务端 archive_jobs）：决定这一行现在处在哪一步。 */
interface ArchiveJob {
  metadata_id: number;
  dir: string;
  state: string;
  src_lib?: number;
  note?: string;
  updated_at?: string;
}

@Entry
@Component
struct OkManagerPage {
  private timers: TimerBag = new TimerBag();

  aboutToDisappear(): void {
    this.timers.clearAll();
  }
  @State items: OkItem[] = [];
  /** 作业状态（待搬 / 搬中 / 已入库 / 取消 / 失败），按 metadata_id 对上每一行。 */
  @State jobs: ArchiveJob[] = [];
  @State total: number = 0;
  @State pendingN: number = 0;
  @State cleanedN: number = 0;
  @State skipN: number = 0;
  @State loading: boolean = true;
  @State busy: boolean = false;
  @State note: string = '';

  aboutToAppear(): void {
    this.load();
  }

  private async load(): Promise<void> {
    this.loading = this.items.length === 0;
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/ok/list?limit=300`, Store.I.token);
      const data = JSON.parse(text) as OkListResp;
      this.items = data.items === undefined || data.items === null ? [] : data.items;
      const c: OkCounts = data.counts === undefined || data.counts === null
        ? { total: 0, pending: 0, cleaned: 0, skip_favorite: 0 }
        : data.counts;
      this.total = c.total || 0;
      this.pendingN = c.pending || 0;
      this.cleanedN = c.cleaned || 0;
      this.skipN = c.skip_favorite || 0;
    } catch (err) {
      const e = err as BusinessError;
      this.note = `读取失败（${e.code}）`;
    }
    await this.loadJobs();
    this.loading = false;
  }

  /** 作业状态：老服务端没有这个端点 → 保持空，界面退回原来的「待清理/已清理」。 */
  private async loadJobs(): Promise<void> {
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/archive/items`, Store.I.token);
      const obj = JSON.parse(text) as Record<string, Object>;
      const raw = obj.items as ArchiveJob[];
      const out: ArchiveJob[] = [];
      if (raw !== undefined && raw !== null) {
        for (let i = 0; i < raw.length; i++) {
          const it: ArchiveJob = raw[i];
          if (it === undefined || it === null) {
            continue;
          }
          out.push({
            metadata_id: Number(it.metadata_id),
            dir: String(it.dir === undefined || it.dir === null ? 'in' : it.dir),
            state: String(it.state === undefined || it.state === null ? '' : it.state),
            note: String(it.note === undefined || it.note === null ? '' : it.note)
          });
        }
      }
      this.jobs = out;
    } catch (err) {
      const e = err as BusinessError;
      console.info(`[amane] archive jobs: ${e.code}`);
    }
  }

  private flash(msg: string): void {
    this.note = msg;
    this.timers.after(() => {
      this.note = '';
    }, 2200);
  }

  private async postAction(body: string, okText: string): Promise<void> {
    if (this.busy) {
      return;
    }
    this.busy = true;
    try {
      await httpPost(`${Store.I.user}/api/user/ok/admin`, Store.I.token, body);
      await this.load();
      this.flash(okText);
    } catch (err) {
      const e = err as BusinessError;
      this.flash(`操作失败（${e.code}）`);
    }
    this.busy = false;
  }

  /** 单条取消「归档」：直接删标记，不需要问（文件不受影响，随时能再标）。 */
  private async unsetOne(t: OkItem): Promise<void> {
    if (this.busy) {
      return;
    }
    this.busy = true;
    try {
      await httpDelete(`${Store.I.user}/api/user/ok/${t.metadata_id}`, Store.I.token);
      await this.load();
      this.flash('已取消「归档」');
    } catch (err) {
      const e = err as BusinessError;
      this.flash(`取消失败（${e.code}）`);
    }
    this.busy = false;
  }

  /** 长按：已清理的重新排队；还没清理的给一句提示，不静默吞掉。 */
  private requeueOne(t: OkItem): void {
    if (!t.cleaned) {
      this.flash('这条还没清理，已在待办队列里');
      return;
    }
    this.postAction(JSON.stringify({ action: 'requeue_cleaned', ids: [t.metadata_id] }),
      '已重新排队，下一轮清理时重试');
  }

  private titleOf(t: OkItem): string {
    const num: string = t.number === undefined || t.number === null ? '' : t.number;
    const title: string = t.title === undefined || t.title === null ? '' : t.title;
    if (num.length > 0 && title.length > 0) {
      return `${num} · ${title}`;
    }
    if (num.length > 0) {
      return num;
    }
    if (title.length > 0) {
      return title;
    }
    return `#${t.metadata_id}`;
  }

  private stateLabel(t: OkItem): string {
    // 2026-11-16：归档改成「入队 → 搬文件 → 搬完才切库」，状态以作业为准。
    const job: ArchiveJob | undefined = this.jobOf(t.metadata_id);
    if (job !== undefined) {
      if (job.state === 'queued') {
        return job.dir === 'out' ? '待移出' : '待搬';
      }
      if (job.state === 'moving') {
        return '搬中…';
      }
      if (job.state === 'done') {
        return job.dir === 'out' ? '已移出归档' : '已归档入库';
      }
      if (job.state === 'cancelled') {
        return '已取消（文件就地保留）';
      }
      if (job.state === 'failed') {
        return '失败·长按重试';
      }
    }
    if (t.cleaned) {
      return '已清理本地';
    }
    if (t.favorite) {
      return '收藏中·跳过';
    }
    return '待清理';
  }

  private stateColor(t: OkItem): string {
    const job: ArchiveJob | undefined = this.jobOf(t.metadata_id);
    if (job !== undefined) {
      if (job.state === 'done') {
        return '#7BC98A';
      }
      if (job.state === 'failed') {
        return Theme.DANGER;
      }
      if (job.state === 'moving') {
        return Theme.GOLD;
      }
    }
    if (t.cleaned) {
      return '#7BC98A';
    }
    if (t.favorite) {
      return Theme.GOLD;
    }
    return Theme.ACCENT;
  }

  private jobOf(mid: number): ArchiveJob | undefined {
    for (let i = 0; i < this.jobs.length; i++) {
      if (this.jobs[i].metadata_id === mid) {
        return this.jobs[i];
      }
    }
    return undefined;
  }

  /** 行内动作按钮：按作业状态给唯一一个该做的动作（2026-11-16 用户要求接上）。 */
  @Builder
  JobBtn(t: OkItem) {
    if (this.jobOf(t.metadata_id) !== undefined) {
      Text(this.jobBtnLabel(t))
        .fontSize(11)
        .fontColor(this.jobBtnColor(t))
        .padding({ left: 10, right: 10, top: 5, bottom: 5 })
        .backgroundColor(Theme.CARD_HI)
        .borderRadius(10)
        .onClick(() => {
          this.jobAct(t);
        })
    }
  }

  private jobBtnLabel(t: OkItem): string {
    const job: ArchiveJob | undefined = this.jobOf(t.metadata_id);
    const state: string = job === undefined ? '' : job.state;
    if (state === 'queued' || state === 'moving') {
      return '取消';
    }
    if (state === 'done') {
      return job !== undefined && job.dir === 'out' ? '取消' : '移出归档';
    }
    return '重试';
  }

  private jobBtnColor(t: OkItem): string {
    const job: ArchiveJob | undefined = this.jobOf(t.metadata_id);
    const state: string = job === undefined ? '' : job.state;
    return state === 'done' ? Theme.ACCENT_INK : Theme.TEXT_DIM;
  }

  private jobAct(t: OkItem): void {
    const job: ArchiveJob | undefined = this.jobOf(t.metadata_id);
    if (job === undefined) {
      return;
    }
    if (job.state === 'done' && job.dir !== 'out') {
      this.postJson('/api/user/archive/restore', JSON.stringify({ ids: [t.metadata_id] }),
        '已加入「移出归档」，文件搬回后才会离开归档库');
      return;
    }
    if (job.state === 'failed' || job.state === 'cancelled'
      || (job.state === 'done' && job.dir === 'out')) {
      this.postJson('/api/user/archive/retry', JSON.stringify({ ids: [t.metadata_id] }),
        '已重新排队');
      return;
    }
    this.cancelJob(t);
  }

  private async cancelJob(t: OkItem): Promise<void> {
    try {
      await httpDelete(`${Store.I.user}/api/user/ok/${t.metadata_id}`, Store.I.token);
      this.flash('已取消（已经搬走的文件就地保留）');
      await this.load();
    } catch (err) {
      const e = err as BusinessError;
      this.flash(`取消失败（${e.code}）`);
    }
  }

  private async postJson(path: string, body: string, okText: string): Promise<void> {
    try {
      await httpPost(`${Store.I.user}${path}`, Store.I.token, body);
      this.flash(okText);
      await this.load();
    } catch (err) {
      const e = err as BusinessError;
      this.flash(`操作失败（${e.code}）`);
    }
  }

  private statCount(kind: string): number {
    if (kind === 'pending') {
      return this.pendingN;
    }
    if (kind === 'cleaned') {
      return this.cleanedN;
    }
    if (kind === 'skip') {
      return this.skipN;
    }
    return this.total;
  }

  private toolEnabled(kind: string): boolean {
    if (kind === 'requeue') {
      return this.cleanedN > 0;
    }
    return true;
  }

  @Builder
  StatChip(label: string, kind: string, color: string) {
    Column({ space: 2 }) {
      Text(`${this.statCount(kind)}`)
        .fontSize(16)
        .fontWeight(FontWeight.Medium)
        .fontColor(color)
      Text(label)
        .fontSize(10)
        .fontColor(Theme.TEXT_FAINT)
    }
    .layoutWeight(1)
    .padding({ top: 10, bottom: 10 })
    .backgroundColor(Theme.CARD)
    .borderRadius(16)
    .border({ width: 0.75, color: Theme.STROKE })
  }

  @Builder
  ToolButton(label: string, kind: string, run: () => void) {
    Text(label)
      .fontSize(12)
      .fontColor(this.toolEnabled(kind) ? Theme.TEXT : Theme.TEXT_FAINT)
      .padding({ left: 14, right: 14, top: 8, bottom: 8 })
      .backgroundColor(this.toolEnabled(kind) ? Theme.CARD_HI : Theme.CARD)
      .borderRadius(10)
      .opacity(this.toolEnabled(kind) ? 1 : 0.45)
      .onClick(() => {
        if (this.toolEnabled(kind)) {
          run();
        }
      })
  }

  @Builder
  OkRow(t: OkItem) {
    Row({ space: 10 }) {
      Image(Store.I.img(t.poster === undefined || t.poster === null ? '' : t.poster))
        .width(40)
        .height(56)
        .objectFit(ImageFit.Cover)
        .backgroundColor(Theme.CARD_HI)
        .borderRadius(6)
        .alt($r('app.media.placeholder'))

      Column({ space: 3 }) {
        Text(this.titleOf(t))
          .fontSize(12)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
        Row({ space: 8 }) {
          Text(this.stateLabel(t))
            .fontSize(10)
            .fontColor(this.stateColor(t))
          Text(t.created_at.length >= 10 ? t.created_at.substring(0, 10) : t.created_at)
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
          if (t.cleaned && t.cleaned_at !== undefined && t.cleaned_at !== null
            && t.cleaned_at.length >= 10) {
            Text(`清于 ${t.cleaned_at.substring(0, 10)}`)
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
          }
        }
      }
      .alignItems(HorizontalAlign.Start)
      .layoutWeight(1)

      this.JobBtn(t)

      Text('›')
        .fontSize(16)
        .fontColor(Theme.TEXT_FAINT)
    }    .width('100%')
    .padding(10)
    // 五十九改：这一行是**整张卡**（Row），不是小胶囊 —— 玻璃配方只给按钮，
    // 大面积玻璃会变成一层洗淡的面板，所以保留实心底。
    .backgroundColor(Theme.CARD)
    .borderRadius(11)
    .alignItems(VerticalAlign.Center)
    .onClick(() => {
      const params: DetailParams = { id: t.metadata_id };
      router.pushUrl({ url: 'pages/DetailPage', params: params });
    })
    .gesture(
      LongPressGesture({ repeat: false })
        .onAction(() => {
          this.requeueOne(t);
        })
    )
  }

  @Builder
  SwipeUnset(t: OkItem) {
    Text('取消')
      .fontSize(13)
      .fontColor('#FFFFFF')
      .width(68)
      .height('100%')
      .textAlign(TextAlign.Center)
      .backgroundColor(Theme.DANGER)
      .borderRadius(11)
      .onClick(() => {
        this.unsetOne(t);
      })
  }

  @Builder
  TitleBar() {
    Column() {
      Row({ space: 8 }) {
        GlassBack({
          mat: true,
          onTap: () => {
          router.back();
          }
        })
        PageTitle({ text: '归档管理', fs: 18 })
        Blank()
        if (this.busy) {
          LoadingProgress()
            .width(18)
            .height(18)
            .color(Theme.ACCENT)
        }
      }
      .height(46)
      .alignItems(VerticalAlign.Center)
      .width('100%')
      .padding({ left: 6, right: Theme.PAGE_PAD })
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.topInset })
  }

  @StorageProp('amaneTopInset') topInset: number = 30;

  /** 导航栈（六十改）：整页套 Navigation 只为拿到「标题栏」这个材质落点。 */
  private navStack: NavPathStack = new NavPathStack();

  /** 标题栏实际高度（内容要让开这么多）。 */
  private barH(): number {
    return this.topInset + 46;
  }

  /** 标题栏配置：高度 = 状态栏 + 46，内容行落在状态栏下面（与媒体库同一套）。 */
  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleBar();
      },
      height: 46 + this.topInset
    };
  }

  /** 真·全屏（七十二改）：窗口铺到系统栏后面；离开本页不关，见 common/PageFullscreen。 */
  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()
        Column() {

  // 六十改：让出浮层标题栏的高度
  Blank().height(this.barH())

        Row({ space: 8 }) {
          this.StatChip('待清理', 'pending', Theme.ACCENT)
          this.StatChip('已清理', 'cleaned', '#7BC98A')
          this.StatChip('收藏跳过', 'skip', Theme.GOLD)
          this.StatChip('合计', 'total', Theme.TEXT)
        }
        .width('100%')
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })

        Row({ space: 8 }) {
          this.ToolButton('刷新', 'refresh', () => {
            this.load();
          })
          this.ToolButton('重新排队已清理', 'requeue', () => {
            this.postAction(JSON.stringify({ action: 'requeue_cleaned' }), '已清理项全部重新排队');
          })
          Blank()
        }
        .width('100%')
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 10 })

        Text(this.note.length > 0 ? this.note : '单击看详情 · 左滑取消「归档」· 长按重新排队')
          .fontSize(10)
          .fontColor(this.note.length > 0 ? Theme.TEXT_DIM : Theme.TEXT_FAINT)
          .width('100%')
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 8, bottom: 2 })

        if (this.loading) {
          Column() {
            LoadingProgress()
              .width(28)
              .height(28)
              .color(Theme.ACCENT)
          }
          .width('100%')
          .layoutWeight(1)
        } else if (this.items.length === 0) {
          Column({ space: 8 }) {
            Text('还没有标「归档」的片子')
              .fontSize(13)
              .fontColor(Theme.TEXT_DIM)
            Text('在影片详情页点「归档」就会进这里；标了之后本地副本会在每天一轮的清理里删掉，网盘那份留在原位置。')
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
              .textAlign(TextAlign.Center)
              .padding({ left: 30, right: 30 })
          }
          .width('100%')
          .layoutWeight(1)
          .justifyContent(FlexAlign.Center)
        } else {
          List({ space: 8 }) {
            ForEach(this.items, (t: OkItem) => {
              ListItem() {
                this.OkRow(t)
              }
              .swipeAction({
                end: {
                  builder: () => {
                    this.SwipeUnset(t);
                  }
                }
              })
            }, (t: OkItem) => `ok-${t.metadata_id}`)
          }
          .width('100%')
          .layoutWeight(1)
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 8, bottom: 20 })
          .scrollBar(BarState.Off)
          .edgeEffect(EdgeEffect.Spring)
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
