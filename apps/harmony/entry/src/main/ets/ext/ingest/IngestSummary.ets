import { BusinessError } from '@kit.BasicServicesKit';
import { router } from '@kit.ArkUI';
import { httpGet, httpPost } from '../../common/Http';
import { Store } from '../../common/Store';
import { Theme } from '../../common/Theme';

interface SummaryCounts {
  pending: number;
  running: number;
  done: number;
  failed: number;
  skipped: number;
}

interface SummaryResp {
  counts: SummaryCounts;
}

/**
 * 私有扩展 favorite_ingest：收藏页顶部的入库汇总与批量操作。
 * 「补入库」把历史收藏全部补进队列，「重试失败」重置所有 failed。
 * public 通道由 tools/release.py 换成同名空壳。
 */
@Component
export struct IngestSummary {
  @Prop @Watch('onRefresh') refreshKey: number = 0;
  @State activeN: number = 0;
  @State doneN: number = 0;
  @State failedN: number = 0;
  @State loaded: boolean = false;
  @State busy: boolean = false;
  @State note: string = '';
  /** 展开面板：默认收起，只留左下角一个圆环，避免压住收藏列表。 */
  @State open: boolean = false;
  private pollTimer: number = -1;

  aboutToAppear(): void {
    this.refresh();
  }

  aboutToDisappear(): void {
    this.stopPolling();
  }

  onRefresh(): void {
    this.refresh();
  }

  private async refresh(): Promise<void> {
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/ingest/summary`, Store.I.token);
      const obj: SummaryResp = JSON.parse(text) as SummaryResp;
      const c: SummaryCounts = obj.counts === undefined || obj.counts === null
        ? { pending: 0, running: 0, done: 0, failed: 0, skipped: 0 }
        : obj.counts;
      this.activeN = (c.pending || 0) + (c.running || 0);
      this.doneN = (c.done || 0) + (c.skipped || 0);
      this.failedN = c.failed || 0;
      this.loaded = true;
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] ingest summary: ${e.code} ${e.message}`);
      return;
    }
    this.syncPolling();
  }

  private syncPolling(): void {
    if (this.activeN <= 0) {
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

  private async admin(body: string, okText: string): Promise<void> {
    if (this.busy) {
      return;
    }
    this.busy = true;
    this.note = '处理中…';
    try {
      await httpPost(`${Store.I.user}/api/user/ingest/requeue`, Store.I.token, body);
      this.note = okText;
      await this.refresh();
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] ingest admin: ${e.code} ${e.message}`);
      this.note = '操作失败';
    }
    this.busy = false;
  }

  build() {
    Column({ space: 10 }) {
      // 展开态：计件 + 两个批量动作 + 管理入口，浮在圆环上方
      if (this.open && this.loaded) {
        Column({ space: 8 }) {
          Row({ space: 6 }) {
            Text('⇩')
              .fontSize(12)
              .fontColor(Theme.ACCENT)
            Text('自动入库')
              .fontSize(12)
              .fontColor(Theme.TEXT)
            Blank()
            Text('✕')
              .fontSize(12)
              .fontColor(Theme.TEXT_FAINT)
              .padding(4)
              .onClick(() => {
                this.open = false;
              })
          }
          .width('100%')

          Text(`待办 ${this.activeN} · 已入库 ${this.doneN} · 失败 ${this.failedN}`)
            .fontSize(10)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')

          Row({ space: 8 }) {
            Text(this.busy ? '处理中…' : '补入库')
              .fontSize(10)
              .fontColor(Theme.ACCENT)
              .padding({ left: 10, right: 10, top: 4, bottom: 4 })
              .backgroundColor(Theme.ACCENT_SOFT)
              .borderRadius(8)
              .onClick(() => {
                this.admin('{"backfill":true}', '已补入历史收藏');
              })
            if (this.failedN > 0) {
              Text('重试失败项')
                .fontSize(10)
                .fontColor(Theme.GOLD)
                .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                .backgroundColor(Theme.CARD_HI)
                .borderRadius(8)
                .onClick(() => {
                  this.admin('{"all_failed":true}', '失败项已重新排队');
                })
            }
            Blank()
          }
          .width('100%')

          if (this.note.length > 0) {
            Text(this.note)
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
              .width('100%')
          }

          Row({ space: 10 }) {
            // 队列明细在设置页的「入库管理」里；这里只放入口，不重复做一遍列表
            Text('管理 ›')
              .fontSize(10)
              .fontColor(Theme.TEXT_DIM)
              .padding({ top: 4, bottom: 4 })
              .onClick(() => {
                router.pushUrl({ url: 'pages/IngestManagerPage' });
              })
            Text('刷新')
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
              .padding({ top: 4, bottom: 4 })
              .onClick(() => {
                this.refresh();
              })
            Blank()
          }
          .width('100%')
        }
        .width(226)
        .padding(12)
        .backgroundColor(Theme.BG_RAISED)
        .borderRadius(14)
        .shadow({ radius: 20, color: '#80000000', offsetY: 6 })
      }

      // 收起态：左下角圆形按钮，待办数做角标
      Stack({ alignContent: Alignment.TopEnd }) {
        Column() {
          Text('⇩')
            .fontSize(18)
            .fontColor(this.activeN > 0 ? Theme.ACCENT : Theme.TEXT_DIM)
        }
        .width(46)
        .height(46)
        .justifyContent(FlexAlign.Center)
        .borderRadius(23)
        .backgroundColor('#33000000')
        .backgroundBlurStyle(BlurStyle.COMPONENT_ULTRA_THICK)
        .border({ width: 1, color: '#33FFFFFF' })
        .onClick(() => {
          this.open = !this.open;
        })

        if (this.activeN > 0) {
          Text(`${this.activeN}`)
            .fontSize(9)
            .fontColor(Theme.ON_ACCENT)
            .constraintSize({ minWidth: 16 })
            .height(16)
            .padding({ left: 4, right: 4 })
            .textAlign(TextAlign.Center)
            .borderRadius(8)
            .backgroundColor(Theme.ACCENT)
            .offset({ x: 4, y: -4 })
        }
      }
    }
    .alignItems(HorizontalAlign.Start)
  }
}
