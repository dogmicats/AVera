import { router } from '@kit.ArkUI';
import { BusinessError } from '@kit.BasicServicesKit';
import { httpGet, httpPost } from '../../common/Http';
import { Store } from '../../common/Store';
import { Theme } from '../../common/Theme';
import { IngestList, IngestTask } from '../../common/Types';
import { safeIngestList } from '../../common/Safe';
import { SectionHead } from '../../view/SectionHead';
import { PurgeConfirmSheet } from './IngestTriage';

/**
 * 私有扩展 favorite_ingest：详情页「自动入库」状态卡。
 * 自包含加载 + 轮询 + 单条重试，核心页面只传 metaId / active。
 * public 通道由 tools/release.py 换成同名空壳，本文件不会出现在公开产物里。
 */
@Component
export struct IngestCard {
  @Prop metaId: number = 0;
  @Prop active: boolean = false;
  @State tasks: IngestTask[] = [];
  @State busy: boolean = false;
  @State note: string = '';
  @State showPurge: boolean = false;
  private pollTimer: number = -1;

  aboutToAppear(): void {
    this.refresh();
  }

  aboutToDisappear(): void {
    this.stopPolling();
  }

  private async refresh(): Promise<void> {
    if (this.metaId <= 0) {
      return;
    }
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/ingest?metadata_id=${this.metaId}`, Store.I.token);
      const obj: IngestList = JSON.parse(text) as IngestList;
      this.tasks = safeIngestList(obj.items);
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] ingest card: ${e.code} ${e.message}`);
      this.note = '状态获取失败';
    }
    this.syncPolling();
  }

  private hasActive(): boolean {
    for (let i = 0; i < this.tasks.length; i++) {
      const s: string = this.tasks[i].status;
      if (s === 'pending' || s === 'running') {
        return true;
      }
    }
    return false;
  }

  /** 有待办才 10 秒刷一次；全部终态自动停，不常驻请求。 */
  private syncPolling(): void {
    if (!this.active || !this.hasActive()) {
      this.stopPolling();
      return;
    }
    if (this.pollTimer < 0) {
      this.pollTimer = setInterval(() => {
        this.refresh();
      }, 10000);
    }
  }

  private stopPolling(): void {
    if (this.pollTimer >= 0) {
      clearInterval(this.pollTimer);
      this.pollTimer = -1;
    }
  }

  /** 只重置这一条失败任务，不动已完成的链路。 */
  private async retryOne(id: number): Promise<void> {
    if (this.busy || id <= 0) {
      return;
    }
    this.busy = true;
    this.note = '正在重试…';
    try {
      await httpPost(`${Store.I.user}/api/user/ingest/requeue`, Store.I.token,
        JSON.stringify({ id: id }));
      this.note = '已重新排队';
      await this.refresh();
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] ingest retry: ${e.code} ${e.message}`);
      this.note = '重试失败';
    }
    this.busy = false;
  }

  /** 显式入库：收藏不再自动触发，这个按钮是唯一入口。 */
  private async enqueue(): Promise<void> {
    if (this.busy || this.metaId <= 0) {
      return;
    }
    this.busy = true;
    this.note = '正在加入队列…';
    try {
      await httpPost(`${Store.I.user}/api/user/ingest/enqueue`, Store.I.token,
        JSON.stringify({ metadata_id: this.metaId }));
      this.note = '已加入入库队列';
      await this.refresh();
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] ingest enqueue: ${e.code} ${e.message}`);
      this.note = '入库请求失败';
    }
    this.busy = false;
  }

  private summary(): string {
    let done: number = 0;
    let failed: number = 0;
    let active: number = 0;
    for (let i = 0; i < this.tasks.length; i++) {
      const s: string = this.tasks[i].status;
      if (s === 'done') {
        done++;
      } else if (s === 'failed' && this.tasks[i].attempts >= 3) {
        failed++;
      } else if (s === 'pending' || s === 'running') {
        active++;
      }
    }
    if (active > 0) {
      return `进行中 ${done}/${this.tasks.length}`;
    }
    if (failed > 0) {
      return `完成 ${done}/${this.tasks.length} · ${failed} 项失败`;
    }
    return `已完成 ${done}/${this.tasks.length}`;
  }

  private statusText(task: IngestTask): string {
    if (task.status === 'pending') {
      return '等待入库';
    }
    if (task.status === 'running') {
      return '入库中…';
    }
    if (task.status === 'done') {
      return '已入库';
    }
    if (task.status === 'failed') {
      return task.attempts >= 3 ? '入库失败' : `失败 · 待重试 ${task.attempts}/3`;
    }
    return task.status.length > 0 ? task.status : '未知';
  }

  private statusColor(status: string): string {
    if (status === 'done') {
      return '#5FD08A';
    }
    if (status === 'running') {
      return Theme.GOLD;
    }
    if (status === 'failed') {
      return Theme.DANGER;
    }
    return Theme.TEXT_FAINT;
  }

  private libLabel(id: number): string {
    if (id === 3) {
      return '网盘JAV';
    }
    if (id === 1) {
      return '网盘破解';
    }
    if (id === 2) {
      return '本地JAV';
    }
    if (id === 5) {
      return '本地破解';
    }
    if (id === 6) {
      return '旧JAV';
    }
    if (id === 7) {
      return '无码流出';
    }
    return `库${id}`;
  }

  @Builder
  PurgeSheetBuilder() {
    PurgeConfirmSheet({
      metaId: this.metaId,
      number: this.tasks.length > 0 && this.tasks[0].number !== undefined ? this.tasks[0].number : '',
      title: '',
      onClose: () => {
        this.showPurge = false;
      },
      onDone: (metadataDeleted: boolean, _freed: number) => {
        this.showPurge = false;
        if (metadataDeleted) {
          router.back();
        } else {
          this.note = '已删除网盘副本（保留本地）';
          this.refresh();
        }
      }
    })
  }

  build() {
    Column({ space: 8 }) {
      Row({ space: 8 }) {
        SectionHead({ title: '手动入库' })
        Blank()
        Text('删除片源…')
          .fontSize(11)
          .fontColor('#FF8FA0')
          .padding({ left: 8, right: 8, top: 4, bottom: 4 })
          .backgroundColor('#24FF5F6E')
          .border({ width: 0.75, color: '#59FF5F6E' })
          .borderRadius(6)
          .onClick(() => {
            this.showPurge = true;
          })
        Text(this.busy ? '…' : '加入队列')
          .fontSize(11)
          .fontColor(Theme.ACCENT_INK)
          .padding({ left: 8, right: 8, top: 4, bottom: 4 })
          .backgroundColor(Theme.ACCENT_SOFT)
          .borderRadius(6)
          .onClick(() => {
            this.enqueue();
          })
      }
      .width('100%')
      .bindSheet($$this.showPurge, this.PurgeSheetBuilder(), {
        height: SheetSize.FIT_CONTENT,
        dragBar: false,
        backgroundColor: Theme.BG,
        blurStyle: BlurStyle.COMPONENT_ULTRA_THICK
      })

      if (this.tasks.length > 0) {
        Column({ space: 8 }) {
          Row({ space: 8 }) {
            SymbolGlyph($r('sys.symbol.download'))
              .fontSize(14)
              .fontColor([Theme.ACCENT])
            Text('入库状态')
              .fontSize(12)
              .fontColor(Theme.TEXT)
            Text(this.summary())
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
              .layoutWeight(1)
              .textAlign(TextAlign.End)
            SymbolGlyph($r('sys.symbol.arrow_clockwise'))
              .fontSize(14)
              .fontColor([Theme.TEXT_FAINT])
              .onClick(() => {
                this.refresh();
              })
          }
          .width('100%')

          ForEach(this.tasks, (task: IngestTask) => {
            Row({ space: 6 }) {
              Text(`${this.libLabel(task.src_lib)} → ${this.libLabel(task.dst_lib)}`)
                .fontSize(11)
                .fontColor(Theme.TEXT_DIM)
                .layoutWeight(1)
              Text(this.statusText(task))
                .fontSize(10)
                .fontColor(this.statusColor(task.status))
              if (task.status === 'failed') {
                Text(this.busy ? '…' : '重试')
                  .fontSize(10)
                  .fontColor(Theme.ACCENT)
                  .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                  .backgroundColor(Theme.ACCENT_SOFT)
                  .borderRadius(6)
                  .onClick(() => {
                    this.retryOne(task.id);
                  })
              }
            }
            .width('100%')
          }, (task: IngestTask) => `ingest-${task.id}`)

          if (this.note.length > 0) {
            Text(this.note)
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
          }
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding({ left: 12, right: 12, top: 10, bottom: 10 })
    .backgroundColor(Theme.CARD)
    .borderRadius(Theme.RADIUS)
    .margin({ top: 12 })
  }
}
