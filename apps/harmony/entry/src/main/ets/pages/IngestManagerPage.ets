import { router } from '@kit.ArkUI';
import { setPageFullScreen } from '../common/PageFullscreen';
import { BusinessError } from '@kit.BasicServicesKit';
import { httpDelete, httpGet, httpPost } from '../common/Http';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { DetailParams, IngestList, IngestTask } from '../common/Types';
import { GlassGlyph, PageTitle, GlassBack} from '../view/GlassKit';
import { SettingsAmbientGlow } from '../view/SettingsKit';

/**
 * 入库管理（self 线专属，`ENABLE_INGEST` 关掉就不注册入口）。
 *
 * 收藏与入库解耦以后，队列不再跟着收藏自动跑，得有个地方看「谁在排队、
 * 谁卡住了、失败原因是什么」：
 *   * 单击 → 那部片的详情页
 *   * 左滑 → 删除（已完成删的是历史记录，未完成的删的是这次入库任务，都有二次确认）
 *   * 长按 → 重试（只对 failed 有实际效果，其它状态会提示）
 *   * 读写的都是私有扩展 favorite_ingest 的 `/api/user/ingest*`，只动台账不碰本地文件
 *
 * 这一页**不进发布版**：public 通道 `ENABLE_INGEST=false`，扩展本身也不打包。
 */
/** 正在处理的那一条（服务端 /ingest/progress 的 current）。 */
interface IngestCurrent {
  id: number;
  metadata_id: number;
  number: string;
  stage: string;
  bytes_done: number;
  bytes_total: number;
  /** 字节百分比；还没开始复制时为 null。 */
  percent: number | null;
  attempts: number;
  started_at: string;
  updated_at: string;
}

interface IngestRecent {
  id: number;
  number: string;
  status: string;
  message: string;
  updated_at: string;
}

/** 入库总进度（2.6.1.12）。 */
interface IngestProgress {
  counts: Record<string, number>;
  total: number;
  done: number;
  failed: number;
  active: number;
  percent: number;
  current: IngestCurrent | null;
  queue_next: string[];
  recent: IngestRecent[];
  avg_seconds: number;
  eta_seconds: number | null;
  updated_at: string;
}

@Entry
@Component
struct IngestManagerPage {
  @State items: IngestTask[] = [];
  @State counts: Record<string, number> = {};
  @State loading: boolean = true;
  @State busy: boolean = false;
  @State note: string = '';
  /** 总进度卡（2.6.1.12）。 */
  @State prog: IngestProgress | null = null;
  private pollId: number = -1;

  aboutToAppear(): void {
    this.load();
    this.loadProgress();
  }

  aboutToDisappear(): void {
    this.stopPoll();
  }

  /** 有任务在跑时每 3 秒刷一次进度；队列空了就停（省电、也省得一直打接口）。 */
  private startPoll(): void {
    if (this.pollId >= 0) {
      return;
    }
    this.pollId = setInterval(() => {
      this.loadProgress();
    }, 3000);
  }

  private stopPoll(): void {
    if (this.pollId >= 0) {
      clearInterval(this.pollId);
      this.pollId = -1;
    }
  }

  private async loadProgress(): Promise<void> {
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/ingest/progress`, Store.I.token);
      this.prog = JSON.parse(text) as IngestProgress;
      if (this.prog !== null && this.prog.active > 0) {
        this.startPoll();
      } else {
        this.stopPoll();
      }
    } catch (err) {
      const e = err as BusinessError;
      // 老服务端没有这个端点：不报错，只是不显示进度卡
      console.info(`[amane] ingest progress: ${e.code}`);
    }
  }

  private async load(): Promise<void> {
    this.loading = this.items.length === 0;
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/ingest?limit=200`, Store.I.token);
      const data = JSON.parse(text) as IngestList;
      this.items = data.items === undefined || data.items === null ? [] : data.items;
      this.counts = data.counts === undefined || data.counts === null ? {} : data.counts;
    } catch (err) {
      const e = err as BusinessError;
      this.note = `读取失败（${e.code}）`;
    }
    this.loading = false;
  }

  private countOf(key: string): number {
    const v: number | undefined = this.counts[key];
    return v === undefined ? 0 : v;
  }

  private fmtSize(n: number): string {
    if (n <= 0) {
      return '0';
    }
    const gb: number = n / 1073741824;
    if (gb >= 1) {
      return `${gb.toFixed(1)} GB`;
    }
    return `${Math.round(n / 1048576)} MB`;
  }

  private fmtEta(sec: number | null): string {
    if (sec === null || sec <= 0) {
      return '';
    }
    if (sec < 60) {
      return `不到 1 分钟`;
    }
    const m: number = Math.round(sec / 60);
    if (m < 60) {
      return `约 ${m} 分钟`;
    }
    return `约 ${Math.floor(m / 60)} 小时 ${m % 60} 分`;
  }

  /**
   * 入库进度卡（2.6.1.12）：总进度条 + 正在处理那条的阶段/百分比 + 剩余估算。
   *
   * 以前这页只有一张任务列表，用户看不出「整体还剩多少、当前卡在哪一步」。
   * 数据来自 /api/user/ingest/progress（worker 每 2 秒上报阶段与字节数）。
   */
  @Builder
  ProgressCard() {
    if (this.prog !== null && this.prog !== undefined && this.prog.total > 0) {
      Column({ space: 8 }) {
        Row({ space: 6 }) {
          Text('入库进度')
            .fontSize(12)
            .fontColor(Theme.TEXT)
          Blank()
          Text(this.prog.active > 0 ? '进行中' : '空闲')
            .fontSize(10)
            .fontColor(this.prog.active > 0 ? Theme.ACCENT_INK : Theme.TEXT_FAINT)
        }
        .width('100%')

        // 总进度条：按「已了结 / 总数」，失败也算走完，否则永远差一截
        Row() {
          Stack({ alignContent: Alignment.Start }) {
            Row()
              .width('100%')
              .height(6)
              .borderRadius(3)
              .backgroundColor(Theme.TEXT_FAINT)
              .opacity(0.25)
            Row()
              .width(`${Math.max(2, Math.min(100, this.prog.percent))}%`)
              .height(6)
              .borderRadius(3)
              .backgroundColor(this.prog.active > 0 ? Theme.ACCENT : '#7BC98A')
          }
          .layoutWeight(1)
          .height(6)

          Text(`${this.prog.percent.toFixed(0)}%`)
            .fontSize(11)
            .fontColor(Theme.TEXT)
            .margin({ left: 8 })
        }
        .width('100%')

        Text(`已入库 ${this.prog.done} · 失败 ${this.prog.failed} · 待处理 ${this.prog.active}（共 ${this.prog.total}）`)
          .fontSize(10)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')

        if (this.prog.current !== null && this.prog.current !== undefined) {
          Column({ space: 2 }) {
            Text(`正在处理：${this.prog.current.number.length > 0 ? this.prog.current.number : '未知番号'} · ${this.prog.current.stage}`)
              .fontSize(11)
              .fontColor(Theme.TEXT)
              .width('100%')
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
            if (this.prog.current.percent !== null && this.prog.current.bytes_total > 0) {
              Row() {
                Stack({ alignContent: Alignment.Start }) {
                  Row()
                    .width('100%')
                    .height(4)
                    .borderRadius(2)
                    .backgroundColor(Theme.TEXT_FAINT)
                    .opacity(0.25)
                  Row()
                    .width(`${Math.max(1, Math.min(100, this.prog.current.percent as number))}%`)
                    .height(4)
                    .borderRadius(2)
                    .backgroundColor(Theme.ACCENT)
                }
                .layoutWeight(1)
                .height(4)

                Text(`${(this.prog.current.percent as number).toFixed(0)}% · ${this.fmtSize(this.prog.current.bytes_done)}/${this.fmtSize(this.prog.current.bytes_total)}`)
                  .fontSize(9)
                  .fontColor(Theme.TEXT_FAINT)
                  .margin({ left: 6 })
              }
              .width('100%')
            }
          }
          .width('100%')
        }

        if (this.fmtEta(this.prog.eta_seconds).length > 0 && this.prog.active > 1) {
          Text(`剩余${this.fmtEta(this.prog.eta_seconds)}（平均每部 ${Math.round(this.prog.avg_seconds)} 秒）`)
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
            .width('100%')
        }

        if (this.prog.queue_next !== undefined && this.prog.queue_next !== null
          && this.prog.queue_next.length > 0) {
          Text(`排队中：${this.prog.queue_next.join('、')}`)
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
            .width('100%')
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
        }
      }
      .width('100%')
      .padding(12)
      .margin({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 8 })
      .borderRadius(12)
      .backgroundColor(Theme.CARD)
    }
  }

  private flash(msg: string): void {
    this.note = msg;
    setTimeout(() => {
      this.note = '';
    }, 2200);
  }

  private async postAction(path: string, body: string, okText: string): Promise<void> {
    if (this.busy) {
      return;
    }
    this.busy = true;
    try {
      await httpPost(`${Store.I.user}${path}`, Store.I.token, body);
      await this.load();
      this.flash(okText);
    } catch (err) {
      const e = err as BusinessError;
      this.flash(`操作失败（${e.code}）`);
    }
    this.busy = false;
  }

  /** 左滑删除：先问一句，再说删的是记录还是任务。 */
  private askDelete(t: IngestTask): void {
    const done: boolean = t.status === 'done' || t.status === 'skipped';
    AlertDialog.show({
      title: done ? '删除这条入库记录？' : '取消这次入库？',
      message: done
        ? `${this.titleOf(t)}\n只删台账（队列里的这条记录），本地文件与目标库都不动。`
        : `${this.titleOf(t)}\n这条还没做完，删掉等于取消本次入库（已拷完的部分不会回滚）。`,
      primaryButton: {
        value: '再想想',
        action: () => {
        }
      },
      secondaryButton: {
        value: done ? '删除记录' : '取消入库',
        fontColor: Theme.DANGER,
        action: () => {
          this.remove(t);
        }
      }
    });
  }

  private async remove(t: IngestTask): Promise<void> {
    if (this.busy) {
      return;
    }
    this.busy = true;
    try {
      await httpDelete(`${Store.I.user}/api/user/ingest/${t.id}`, Store.I.token);
      await this.load();
      this.flash('已删除');
    } catch (err) {
      const e = err as BusinessError;
      this.flash(`删除失败（${e.code}）`);
    }
    this.busy = false;
  }

  private requeue(t: IngestTask): void {
    if (t.status !== 'failed') {
      this.flash('只有失败的条目可以重试');
      return;
    }
    this.postAction('/api/user/ingest/requeue', JSON.stringify({ id: t.id }), '已重新排队');
  }

  private statusLabel(s: string): string {
    if (s === 'pending') {
      return '待入库';
    }
    if (s === 'running') {
      return '入库中';
    }
    if (s === 'done') {
      return '已完成';
    }
    if (s === 'failed') {
      return '失败';
    }
    if (s === 'skipped') {
      return '跳过';
    }
    return s;
  }

  private statusColor(s: string): string {
    if (s === 'done') {
      return '#7BC98A';
    }
    if (s === 'failed') {
      return Theme.DANGER;
    }
    if (s === 'running') {
      return Theme.ACCENT;
    }
    if (s === 'skipped') {
      return Theme.TEXT_FAINT;
    }
    return Theme.TEXT_DIM;
  }

  private titleOf(t: IngestTask): string {
    const num: string = t.number === undefined ? '' : t.number;
    const title: string = t.title === undefined ? '' : t.title;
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

  private toolEnabled(kind: string): boolean {
    if (kind === 'retry') {
      return this.countOf('failed') > 0;
    }
    if (kind === 'clear') {
      return this.countOf('done') + this.countOf('skipped') > 0;
    }
    return true;
  }

  @Builder
  StatChip(label: string, statusKey: string, color: string) {
    Column({ space: 2 }) {
      Text(`${this.countOf(statusKey)}`)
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

  /** 工具条按钮：通过静态 kind 直读 this.toolEnabled(kind)，避免 @Builder 按值传参不刷新。 */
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
  TaskRow(t: IngestTask) {
    Row({ space: 10 }) {
      Image(Store.I.img(t.poster === undefined ? '' : t.poster))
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
          Text(this.statusLabel(t.status))
            .fontSize(10)
            .fontColor(this.statusColor(t.status))
          Text(`库 ${t.src_lib} → ${t.dst_lib}`)
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
          if (t.attempts > 0) {
            Text(`第 ${t.attempts} 次`)
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
          }
        }
        if (t.message !== undefined && t.message !== null && t.message.length > 0) {
          Text(t.message)
            .fontSize(10)
            .fontColor(t.status === 'failed' ? Theme.DANGER : Theme.TEXT_FAINT)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }
      }
      .alignItems(HorizontalAlign.Start)
      .layoutWeight(1)

      Text('›')
        .fontSize(16)
        .fontColor(Theme.TEXT_FAINT)
    }
    .width('100%')
    .padding(10)
    .backgroundColor(Theme.CARD)
    .borderRadius(11)
    .alignItems(VerticalAlign.Center)
    .onClick(() => {
      const params: DetailParams = { id: t.metadata_id };
      router.pushUrl({ url: 'pages/DetailPage', params: params });
    })
    // 长按 = 重试（失败的可重排，其它状态给一句提示，不静默吞掉）
    .gesture(
      LongPressGesture({ repeat: false })
        .onAction(() => {
          this.requeue(t);
        })
    )
  }

  @Builder
  SwipeDelete(t: IngestTask) {
    Text('删除')
      .fontSize(13)
      .fontColor('#FFFFFF')
      .width(68)
      .height('100%')
      .textAlign(TextAlign.Center)
      .backgroundColor(Theme.DANGER)
      .borderRadius(11)
      .onClick(() => {
        this.askDelete(t);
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
        PageTitle({ text: '入库管理', fs: 18 })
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
          this.StatChip('待入库', 'pending', Theme.TEXT)
          this.StatChip('入库中', 'running', Theme.ACCENT)
          this.StatChip('已完成', 'done', '#7BC98A')
          this.StatChip('失败', 'failed', Theme.DANGER)
        }
        .width('100%')
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })

        this.ProgressCard()

        Row({ space: 8 }) {
          this.ToolButton('刷新', 'refresh', () => {
            this.load();
          })
          this.ToolButton('重试全部失败', 'retry', () => {
            this.postAction('/api/user/ingest/requeue', JSON.stringify({ all_failed: true }),
              '失败项已重新排队');
          })
          this.ToolButton('清理已完成', 'clear', () => {
            this.postAction('/api/user/ingest/clear-done', '{}', '已清理完成记录');
          })
          Blank()
        }
        .width('100%')
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 10 })

        Text(this.note.length > 0 ? this.note : '单击看详情 · 左滑删除 · 长按重试')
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
            Text('队列是空的')
              .fontSize(13)
              .fontColor(Theme.TEXT_DIM)
            Text('在影片详情页点「加入队列」才会进这里；收藏本身已经不会自动入库了。')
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
            ForEach(this.items, (t: IngestTask) => {
              ListItem() {
                this.TaskRow(t)
              }
              .swipeAction({
                end: {
                  builder: () => {
                    this.SwipeDelete(t);
                  }
                }
              })
            }, (t: IngestTask) => `ing-${t.id}`)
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
