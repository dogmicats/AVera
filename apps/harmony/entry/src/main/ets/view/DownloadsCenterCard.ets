import { httpGet, httpPost } from '../common/Http';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';

interface DownloadTaskItem {
  id: string;
  revision: number;
  title?: string;
  number?: string;
  provider?: string;
  provider_label?: string;
  state?: string;
  status_label?: string;
  progress?: number;
  error_text?: string;
  can_move_to_backup?: boolean;
}

interface DownloadsListResp {
  items?: DownloadTaskItem[];
  tasks?: DownloadTaskItem[];
  counts?: Record<string, number>;
}

/**
 * 移动端下载中心（同步 Web 端下载队列、失败转备用、批量核对）：
 * - GET /api/v1/downloads?tab=active|review|completed
 * - POST /api/v1/downloads/tasks/{id} ({ action: 'move_to_backup'|'check'|'dismiss'|'pause'|'resume', revision })
 * - POST /api/v1/downloads/review-batch ({ action: 'recheck_all'|'confirm_arrivals'|'move_to_backup'|'dismiss_failed' })
 */
@Component
export struct DownloadsCenterCard {
  @State tab: string = 'review'; // 'active' | 'review' | 'completed'
  @State tasks: DownloadTaskItem[] = [];
  @State loading: boolean = true;
  @State busyId: string = '';
  @State batchBusy: boolean = false;
  @State feedback: string = '';

  aboutToAppear(): void {
    this.load();
  }

  private async load(): Promise<void> {
    this.loading = true;
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/downloads?tab=${this.tab}`, Store.I.token);
      const data: DownloadsListResp = JSON.parse(raw) as DownloadsListResp;
      const list: DownloadTaskItem[] = Array.isArray(data.items)
        ? data.items
        : (Array.isArray(data.tasks) ? data.tasks : []);
      this.tasks = list;
    } catch (_err) {
      this.tasks = [];
      this.feedback = '读取下载中心失败，请检查权限或稍后重试';
    } finally {
      this.loading = false;
    }
  }

  private async runTaskAction(t: DownloadTaskItem, action: string, okMsg: string): Promise<void> {
    if (this.busyId.length > 0 || t.id.length === 0) { return; }
    this.busyId = t.id;
    this.feedback = '';
    try {
      await httpPost(
        `${Store.I.user}/api/v1/downloads/tasks/${encodeURIComponent(t.id)}`,
        Store.I.token,
        JSON.stringify({ action: action, revision: Math.max(1, t.revision || 1) })
      );
      this.feedback = okMsg;
      await this.load();
    } catch (_err) {
      this.feedback = '操作未生效，任务状态可能已刷新';
      await this.load();
    } finally {
      this.busyId = '';
    }
  }

  private async runReviewBatch(action: string, okMsg: string): Promise<void> {
    if (this.batchBusy) { return; }
    this.batchBusy = true;
    this.feedback = '';
    try {
      await httpPost(
        `${Store.I.user}/api/v1/downloads/review-batch`,
        Store.I.token,
        JSON.stringify({ action: action })
      );
      this.feedback = okMsg;
      await this.load();
    } catch (_err) {
      this.feedback = '批量操作失败，请检查备用服务配置';
    } finally {
      this.batchBusy = false;
    }
  }

  build() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        ForEach(['active', 'review', 'completed'], (k: string) => {
          Text(k === 'active' ? '进行中' : (k === 'review' ? '待核对' : '已完成'))
            .fontSize(12.5)
            .fontWeight(this.tab === k ? FontWeight.Bold : FontWeight.Normal)
            .fontColor(this.tab === k ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            .padding({ left: 12, right: 12, top: 6, bottom: 6 })
            .backgroundColor(this.tab === k ? Theme.ACCENT : Theme.CARD)
            .borderRadius(Theme.R_PILL)
            .onClick(() => {
              if (this.tab !== k) {
                this.tab = k;
                this.load();
              }
            })
        }, (k: string) => `dtab-${k}-${this.tab}`)
        Blank()
        Text('刷新')
          .fontSize(12)
          .fontColor(Theme.ACCENT_INK)
          .onClick(() => { this.load(); })
      }
      .width('100%')

      if (this.tab === 'review' && this.tasks.length > 0) {
        Flex({ wrap: FlexWrap.Wrap }) {
          Text('全部重查')
            .fontSize(11.5)
            .fontColor(Theme.TEXT)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD)
            .borderRadius(10)
            .margin({ right: 6, bottom: 6 })
            .onClick(() => { this.runReviewBatch('recheck_all', '已触发待核对任务全部重查'); })
          Text('失败转备用')
            .fontSize(11.5)
            .fontColor('#E6BC7B')
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor('#22E6BC7B')
            .borderRadius(10)
            .margin({ right: 6, bottom: 6 })
            .onClick(() => { this.runReviewBatch('move_to_backup', '已将失败任务批量转入备用下载服务'); })
          Text('批量确认入库')
            .fontSize(11.5)
            .fontColor('#9EF0C8')
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor('#2234D399')
            .borderRadius(10)
            .margin({ right: 6, bottom: 6 })
            .onClick(() => { this.runReviewBatch('confirm_arrivals', '已批量确认到位任务'); })
          Text('清理失败')
            .fontSize(11.5)
            .fontColor('#FF8FA0')
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor('#22FF5252')
            .borderRadius(10)
            .margin({ bottom: 6 })
            .onClick(() => { this.runReviewBatch('dismiss_failed', '已清理失败记录'); })
        }
        .width('100%')
      }

      if (this.feedback.length > 0) {
        Text(this.feedback)
          .fontSize(12)
          .fontColor(Theme.ACCENT_INK)
          .width('100%')
      }

      if (this.loading) {
        Column() {
          LoadingProgress().width(24).height(24).color(Theme.ACCENT)
        }
        .width('100%')
        .height(100)
        .justifyContent(FlexAlign.Center)
      } else if (this.tasks.length === 0) {
        Text(this.tab === 'active' ? '当前没有进行中的下载任务'
          : (this.tab === 'review' ? '当前没有待核对任务' : '暂无已完成记录'))
          .fontSize(12.5)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
          .textAlign(TextAlign.Center)
          .padding({ top: 24, bottom: 24 })
      } else {
        Column({ space: 8 }) {
          ForEach(this.tasks, (t: DownloadTaskItem) => {
            Column({ space: 6 }) {
              Row({ space: 8 }) {
                Text(t.number !== undefined && t.number.length > 0 ? `${t.number} · ${t.title || ''}` : (t.title || t.id))
                  .fontSize(13)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                  .maxLines(1)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                  .layoutWeight(1)
                Text(t.status_label || t.state || '')
                  .fontSize(10.5)
                  .fontColor(Theme.ACCENT_INK)
              }
              .width('100%')

              Text(`${t.provider_label || t.provider || '下载服务'}${t.error_text ? ' · ' + t.error_text : ''}`)
                .fontSize(11)
                .fontColor(t.error_text ? '#FF8FA0' : Theme.TEXT_DIM)
                .maxLines(2)
                .width('100%')

              if (this.tab !== 'completed') {
                Row({ space: 8 }) {
                  Text('核对')
                    .fontSize(11.5)
                    .fontColor(Theme.TEXT)
                    .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                    .backgroundColor(Theme.BG_RAISED)
                    .borderRadius(8)
                    .onClick(() => { this.runTaskAction(t, 'check', '已重新核对状态'); })
                  Text('转备用')
                    .fontSize(11.5)
                    .fontColor('#E6BC7B')
                    .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                    .backgroundColor('#22E6BC7B')
                    .borderRadius(8)
                    .onClick(() => { this.runTaskAction(t, 'move_to_backup', '已转入备用下载服务'); })
                  Text('移除')
                    .fontSize(11.5)
                    .fontColor('#FF8FA0')
                    .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                    .backgroundColor('#1FFF5252')
                    .borderRadius(8)
                    .onClick(() => { this.runTaskAction(t, 'dismiss', '已移出列表'); })
                }
                .width('100%')
              }
            }
            .width('100%')
            .padding(12)
            .backgroundColor(Theme.CARD)
            .borderRadius(12)
            .border({ width: 0.75, color: Theme.STROKE })
          }, (t: DownloadTaskItem) => `dt-${t.id}-${t.revision}-${t.state || ''}`)
        }
        .width('100%')
      }
    }
    .width('100%')
  }
}
