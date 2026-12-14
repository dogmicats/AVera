import { BusinessError } from '@kit.BasicServicesKit';
import { httpGet, httpPost } from '../../common/Http';
import { Store } from '../../common/Store';
import { Theme } from '../../common/Theme';
import { sizeText } from '../../common/Util';
import { Haptics } from '../../common/Haptics';
import {
  DeleteFilePlan, DeletePlan, DeleteResult, DeleteResultItem, emptyFilePlan, emptyPlan, safePlan, safeResult
} from './DeleteTypes';

/**
 * 私有扩展 local_delete：详情页**文件行**的「右滑删除」。
 *
 * 这是个包装组件：把文件行当 content 传进来，自己只管手势、左边缘底板和确认弹层。
 * public 通道用空壳 stub 顶替（只渲染 content），所以核心 DetailPage 里看不到删除逻辑。
 *
 * 为什么要逐文件：一部片子经常挂着多个副本（网盘 + 本地、或去重脚本还没跑到），
 * 要删的是「多出来的那一个资源」，不是整个条目。所以弹层里给两个动作：
 *   · 连目录一起删（去重时选这个，整个目录 nfo/海报一起走）
 *   · 只删这个文件（目录里还剩 nfo / 海报，适合局部清理）
 * 两个动作各自有服务端体检，被拦的原因会直接显示出来。
 *
 * 本地盘（/media）与网盘挂载（/media2，CD2→115）都能删。网盘那一行会多一个「网盘」
 * 标记并写明「删的是云上的真实文件」——网盘删掉不等于本地缓存没了，说清楚再让人按。
 */

const TRIGGER: number = 72;     // 拖过这么多 vp 松手就算要删
const PANEL_W: number = 112;    // 底板宽度
const MAX_DX: number = 132;     // 拖再远也只走这么远

@Component
export struct FileDeleteRow {
  @Prop metaId: number = 0;
  @Prop fileId: number = 0;
  @Prop number: string = '';
  /** 点这一行（播这个版本）。点击由本组件代理，滑动过就不算点击。 */
  onTap: () => void = () => {};
  /** 删成功后通知详情页（fileId + mode + 释放字节），由父页面把这一行去掉。 */
  onDeleted: (fileId: number, mode: string, freed: number) => void = () => {};
  /** 文件行本身。 */
  @BuilderParam content: () => void = this.emptyContent;

  @State dx: number = 0;
  @State sheet: boolean = false;
  @State loading: boolean = false;
  @State busy: boolean = false;
  @State entry: DeleteFilePlan = emptyFilePlan();
  @State result: DeleteResult | undefined = undefined;
  @State tip: string = '';
  /** 这一行的实测高度：底板不能再写 height('100%')，否则在列表里会被撑开 */
  @State rowH: number = 44;
  private holdTimer: number = -1;
  /** 最后一次拖动的时间：右滑松手后紧接着的 click 不算「点这一行」。 */
  private dragAt: number = 0;
  /** 是否已经划过触发线（决定触感在哪一下响，见 onDrag）。 */
  private armed: boolean = false;

  aboutToAppear(): void {
    this.dx = 0;
  }

  @Builder
  emptyContent(): void {
  }

  // -- 手势 ---------------------------------------------------------------

  private armHold(): void {
    if (this.holdTimer > 0) {
      clearTimeout(this.holdTimer);
    }
    this.holdTimer = setTimeout(() => {
      this.holdTimer = -1;
      if (!this.sheet && this.dx > 0) {
        this.springBack();
      }
    }, 1500);
  }

  private disarmHold(): void {
    if (this.holdTimer > 0) {
      clearTimeout(this.holdTimer);
      this.holdTimer = -1;
    }
  }

  private onDrag(event: GestureEvent): void {
    if (this.sheet) {
      return;
    }
    const raw: number = event.offsetX;
    if (raw <= 0) {
      this.dx = 0;
      return;
    }
    const value: number = raw <= TRIGGER ? raw : TRIGGER + (raw - TRIGGER) * 0.3;
    this.dx = Math.min(value, MAX_DX);
    // 划过触发线的那一下给一记触感（2.6.1.18）：像拨片落到卡位，
    // 用户不用看文字也知道「松手就会删」。回收到 60% 以内才算退档，避免抖动连震。
    if (raw >= TRIGGER && !this.armed) {
      this.armed = true;
      Haptics.snap();
    } else if (raw < TRIGGER * 0.6) {
      this.armed = false;
    }
    this.dragAt = Date.now();
    this.armHold();
  }

  private onRelease(): void {
    if (this.sheet) {
      return;
    }
    this.disarmHold();
    this.dragAt = Date.now();
    const hit: boolean = this.dx >= TRIGGER * 0.85;
    this.springBack();
    if (hit) {
      this.openSheet();
    }
  }

  private springBack(): void {
    animateTo({ duration: 160, curve: Curve.EaseOut }, () => {
      this.dx = 0;
    });
    setTimeout(() => {
      this.dx = 0;
    }, 220);
  }

  // -- 数据 ---------------------------------------------------------------

  private async openSheet(): Promise<void> {
    this.dx = 0;
    this.sheet = true;
    this.loading = true;
    this.tip = '';
    this.result = undefined;
    this.entry = emptyFilePlan();
    if (this.metaId <= 0 || this.fileId <= 0) {
      this.loading = false;
      this.tip = '没拿到影片 / 文件 id';
      return;
    }
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/ldel/${this.metaId}`, Store.I.token);
      const plan: DeletePlan = safePlan(JSON.parse(text) as DeletePlan);
      let found: DeleteFilePlan = emptyFilePlan();
      for (let i = 0; i < plan.files.length; i++) {
        if (plan.files[i].file_id === this.fileId) {
          found = plan.files[i];
        }
      }
      if (found.file_id <= 0) {
        this.tip = plan.reason.length > 0 ? plan.reason : '服务端没有这个文件的记录';
      } else {
        this.entry = found;
      }
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] ldel preview: ${e.code} ${e.message}`);
      this.tip = e.code === 404
        ? '服务端没装 local_delete 扩展，删不了'
        : `读取要删的内容失败（${e.code}）`;
    }
    this.loading = false;
  }

  private async doDelete(mode: string): Promise<void> {
    if (this.busy || this.fileId <= 0) {
      return;
    }
    this.busy = true;
    this.tip = '';
    try {
      const body: string = JSON.stringify({
        'confirm': true, 'file_id': this.fileId, 'mode': mode
      });
      const text: string = await httpPost(
        `${Store.I.user}/api/user/ldel/${this.metaId}`, Store.I.token, body);
      this.result = safeResult(JSON.parse(text) as DeleteResult);
      // 删除真的落地了才震（2.6.1.18）：失败也震会让人以为删了
      Haptics.thud();
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] ldel delete: ${e.code} ${e.message}`);
      this.tip = e.code === 409 || e.code === 400
        ? '服务端拒绝删除（弹层里的拦截原因就是它）'
        : `删除失败（${e.code}）`;
    }
    this.busy = false;
  }

  private folderPath(): string {
    return this.entry.folder_host.length > 0 ? this.entry.folder_host : this.entry.folder;
  }

  private freedText(): string {
    return this.result === undefined || this.result.freed <= 0
      ? '' : `释放 ${sizeText(this.result.freed)}`;
  }

  private resultTail(): string {
    if (this.result === undefined) {
      return '';
    }
    return this.result.entry_removed
      ? '库里已经没有这部片子的可播文件，收藏 / 观看记录一并清掉了'
      : '这部片子还有别的副本在库里，条目保留';
  }

  private folderLabel(): string {
    if (this.entry.folder_blocked.length > 0) {
      return '连目录（已拦）';
    }
    const size: string = sizeText(this.entry.folder_size);
    return size.length > 0 ? `连目录一起删 · ${size}` : `连目录一起删（${this.entry.folder_files} 个文件）`;
  }

  // -- 弹层 ---------------------------------------------------------------

  @Builder
  Target() {
    Column({ space: 5 }) {
      Text(this.entry.name.length > 0 ? this.entry.name : this.entry.path)
        .fontSize(11)
        .fontColor(Theme.TEXT)
        .maxLines(2)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .width('100%')
      Row({ space: 6 }) {
        Text(this.entry.library.length > 0 ? this.entry.library : '资源')
          .fontSize(9)
          .fontColor(Theme.ACCENT)
          .padding({ left: 5, right: 5, top: 1, bottom: 1 })
          .backgroundColor(Theme.ACCENT_SOFT)
          .borderRadius(4)
        if (this.entry.cloud) {
          Text('网盘')
            .fontSize(9)
            .fontColor(Theme.GOLD)
            .padding({ left: 5, right: 5, top: 1, bottom: 1 })
            .backgroundColor('#1FFFC46B')
            .borderRadius(4)
        }
        Text(`目录内 ${this.entry.folder_files} 个文件`)
          .fontSize(9)
          .fontColor(Theme.TEXT_FAINT)
        if (this.entry.size > 0) {
          Text(sizeText(this.entry.size))
            .fontSize(9)
            .fontColor(Theme.TEXT_FAINT)
        }
      }
      .width('100%')

      Text(this.folderPath())
        .fontSize(9)
        .fontColor(Theme.TEXT_FAINT)
        .maxLines(1)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .width('100%')
    }
    .alignItems(HorizontalAlign.Start)
    .width('100%')
    .padding({ left: 9, right: 9, top: 7, bottom: 7 })
    .backgroundColor(Theme.CARD)
    .borderRadius(8)
    .border({ width: 0.5, color: '#1AFFFFFF' })
  }

  @Builder
  ResultView() {
    Column({ space: 8 }) {
      Row({ space: 8 }) {
        Text('✓')
          .fontSize(15)
          .fontColor('#FFFFFF')
          .width(26)
          .height(26)
          .textAlign(TextAlign.Center)
          .borderRadius(13)
          .backgroundColor(Theme.DANGER)
        Column({ space: 2 }) {
          Text(this.result !== undefined && this.result.mode === 'folder'
            ? '已删除整个目录' : '已删除这个文件')
            .fontSize(14)
            .fontColor(Theme.TEXT)
            .fontWeight(FontWeight.Bold)
          if (this.freedText().length > 0) {
            Text(this.freedText())
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
          }
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)
      }
      .width('100%')

      if (this.result !== undefined) {
        ForEach(this.result.deleted, (item: DeleteResultItem) => {
          Text(item.path)
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')
        }, (item: DeleteResultItem) => `res-${item.path}`)
      }

      Text(this.resultTail())
        .fontSize(10)
        .fontColor(Theme.TEXT_FAINT)
        .width('100%')
    }
    .alignItems(HorizontalAlign.Start)
    .width('100%')
  }

  @Builder
  ConfirmSheet() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        Column({ space: 1 }) {
          Text(this.result !== undefined ? '删除完成' : '删除这个资源？')
            .fontSize(15)
            .fontWeight(FontWeight.Bold)
            .fontColor(Theme.TEXT)
          Text(this.number)
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)
        Text('✕')
          .fontSize(13)
          .fontColor(Theme.TEXT_DIM)
          .width(26)
          .height(26)
          .textAlign(TextAlign.Center)
          .onClick(() => {
            this.sheet = false;
          })
      }
      .width('100%')

      if (this.loading) {
        Column() {
          LoadingProgress()
            .width(22)
            .height(22)
            .color(Theme.ACCENT)
        }
        .width('100%')
        .height(64)
        .justifyContent(FlexAlign.Center)
      } else if (this.result !== undefined) {
        this.ResultView()
      } else if (this.tip.length > 0) {
        Text(this.tip)
          .fontSize(11)
          .fontColor(Theme.GOLD)
          .width('100%')
      } else {
        this.Target()

        Column({ space: 2 }) {
          if (this.entry.cloud) {
            Text('网盘资源：删的是 115 上的真实文件，不是本地缓存')
              .fontSize(9)
              .fontColor(Theme.GOLD)
              .width('100%')
          }
          Text(this.entry.cloud
            ? '「连目录」= 整个文件夹一起删（nfo / 海报也走）'
            : '「连目录」= 整个文件夹一起删（nfo / 海报也走，不进回收站）')
            .fontSize(9)
            .fontColor(Theme.DANGER)
            .width('100%')
          Text('「只删文件」= 只删这一个视频，同目录的 nfo / 海报留下')
            .fontSize(9)
            .fontColor(Theme.TEXT_FAINT)
            .width('100%')
          if (this.entry.folder_blocked.length > 0) {
            Text(`连目录不可用：${this.entry.folder_blocked}`)
              .fontSize(9)
              .fontColor(Theme.GOLD)
              .maxLines(2)
              .width('100%')
          }
        }
        .alignItems(HorizontalAlign.Start)
        .width('100%')
        .padding({ left: 8, right: 8, top: 6, bottom: 6 })
        .backgroundColor('#1FFF5A5A')
        .borderRadius(8)
      }

      if (this.result !== undefined) {
        Button('完成')
          .width('100%')
          .height(40)
          .fontSize(14)
          .fontColor('#FFFFFF')
          .backgroundColor(Theme.DANGER)
          .borderRadius(20)
          .onClick(() => {
            this.sheet = false;
            const mode: string = this.result !== undefined ? this.result.mode : 'file';
            const freed: number = this.result !== undefined ? this.result.freed : 0;
            this.onDeleted(this.fileId, mode, freed);
          })
      } else if (!this.loading && this.tip.length === 0) {
        Row({ space: 8 }) {
          Button('取消')
            .layoutWeight(1)
            .height(40)
            .fontSize(13)
            .fontColor(Theme.TEXT)
            .backgroundColor(Theme.CARD)
            .borderRadius(20)
            .onClick(() => {
              this.sheet = false;
            })
          Button(this.folderLabel())
            .layoutWeight(2)
            .height(40)
            .fontSize(12)
            .fontColor('#FFFFFF')
            .backgroundColor(this.entry.folder_blocked.length > 0 ? Theme.CARD_HI : Theme.DANGER)
            .borderRadius(20)
            .enabled(this.entry.folder_blocked.length === 0 && !this.busy)
            .onClick(() => {
              this.doDelete('folder');
            })
        }
        .width('100%')

        // 次选动作用文字链，不再占一个 44vp 的大按钮
        Text(this.busy ? '删除中…' : '只删这个文件')
          .fontSize(12)
          .fontColor(this.entry.file_blocked.length === 0 ? Theme.TEXT_DIM : Theme.TEXT_FAINT)
          .height(26)
          .width('100%')
          .textAlign(TextAlign.Center)
          .enabled(this.entry.file_blocked.length === 0 && !this.busy)
          .onClick(() => {
            this.doDelete('file');
          })
      }
    }
    .width('100%')
    .padding({ left: 16, right: 16, top: 14, bottom: 14 })
    .alignItems(HorizontalAlign.Start)
  }

  build() {
    Stack({ alignContent: Alignment.Start }) {
      // 左边缘底板：行内容右移多少就露出多少
      Row({ space: 6 }) {
        Text('🗑')
          .fontSize(15)
        Text(this.dx >= TRIGGER * 0.85 ? '松手' : '删除')
          .fontSize(10)
          .fontColor('#FFFFFF')
      }
      .width(PANEL_W)
      .height(this.rowH)
      .padding({ left: 8, right: 6 })
      .justifyContent(FlexAlign.Center)
      .linearGradient({ angle: 90, colors: [[Theme.DANGER, 0.0], ['#B32E2E', 1.0]] })
      .opacity(this.dx > 2 ? 1 : 0)

      Column() {
        this.content()
      }
      .width('100%')
      .borderRadius(8)
      .onAreaChange((_old: Area, now: Area) => {
        const h: number = Number(now.height);
        if (h > 0 && Math.abs(h - this.rowH) > 1) {
          this.rowH = h;
        }
      })
      .translate({ x: this.dx })
      // 点击也走这里：右滑过 / 弹层开着的时候不许顺带把「播放」点了
      .onClick(() => {
        if (this.sheet || this.dx !== 0 || Date.now() - this.dragAt < 350) {
          return;
        }
        this.onTap();
      })
      // 手指抬起一定要收尾：PanGesture 的 onActionEnd 偶尔收不到，
      // 只靠它会让这一行停在右边不动。onTouch 兜底。
      .onTouch((event: TouchEvent) => {
        if (event.type === TouchType.Up || event.type === TouchType.Cancel) {
          if (!this.sheet && this.dx > 0) {
            this.onRelease();
          }
        }
      })
      .parallelGesture(
        PanGesture({ direction: PanDirection.Right, distance: 20 })
          .onActionUpdate((event: GestureEvent) => {
            this.onDrag(event);
          })
          .onActionEnd(() => {
            this.onRelease();
          })
          .onActionCancel(() => {
            this.springBack();
          })
      )
    }
    .width('100%')
    .clip(true)
    .bindSheet($$this.sheet, this.ConfirmSheet(), {
      // 高度跟内容走：固定 480vp 在手机上是「糊满整屏」
      height: SheetSize.FIT_CONTENT,
      dragBar: true,
      showClose: false,
      backgroundColor: Theme.BG_RAISED,
      onDisappear: () => {
        this.dx = 0;
      }
    })
  }
}
