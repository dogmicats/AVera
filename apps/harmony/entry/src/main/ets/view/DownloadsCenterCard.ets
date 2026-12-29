import { httpGet, httpPost } from '../common/Http';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';

interface DownloadTaskItem {
  task_id?: string;
  id?: string;
  revision?: number;
  title?: string;
  canonical_key?: string;
  number?: string;
  provider?: string;
  provider_label?: string;
  state?: string;
  status_label?: string;
  progress?: number;
  reason?: string;
  error_text?: string;
  actions?: string[];
  can_move_to_backup?: boolean;
}

interface DownloadsListResp {
  items?: DownloadTaskItem[];
  tasks?: DownloadTaskItem[];
  total?: number;
  counts?: Record<string, number>;
}

interface ReviewBatchResp {
  ok?: boolean;
  moved?: number;
  confirmed?: number;
  dismissed?: number;
  reconciled?: number;
  rechecked?: number;
  skipped?: number;
  failed?: number;
  error?: string;
}

const CARD_STATES: Record<string, string> = {
  'queued': '排队中',
  'waiting_login': '等待连接账号',
  'waiting_destination': '待选目录',
  'waiting_quota': '排队等额度',
  'waiting_space': '空间不足',
  'waiting_resource': '等待资源',
  'sending': '正在提交',
  'submitted': '已提交',
  'running': '下载中',
  'downloaded': '云端完成待入库',
  'needs_review': '待核对',
  'failed': '失败',
  'completed': '已入库',
  'cancelled': '已取消',
};

const CARD_PROVIDERS: Record<string, string> = {
  '115': '115 网盘',
  'thunder': '迅雷云盘',
};

/**
 * 移动端下载中心（同步 Web 端下载队列、失败转备用、批量核对）：
 * - GET /api/v1/downloads?tab=active|review|completed
 * - POST /api/v1/downloads/tasks/{id} ({ action: 'move_to_backup'|'check'|'dismiss'|'pause'|'resume', revision })
 * - POST /api/v1/downloads/review-batch ({ action: 'recheck_all'|'confirm_arrivals'|'move_to_backup'|'dismiss_failed' })
 */
@Component
export struct DownloadsCenterCard {
  @State tab: string = 'active'; // 'active' | 'review' | 'completed'
  @State tasks: DownloadTaskItem[] = [];
  @State totalCount: number = 0;
  @State tabCounts: Record<string, number> = {};
  @State loading: boolean = true;
  @State busyId: string = '';
  @State batchBusy: boolean = false;
  @State feedback: string = '';

  private taskIdOf(t: DownloadTaskItem): string {
    const a: string = t.task_id !== undefined ? t.task_id.trim() : '';
    if (a.length > 0) { return a; }
    return t.id !== undefined ? t.id.trim() : '';
  }

  private taskCodeOf(t: DownloadTaskItem): string {
    const a: string = t.canonical_key !== undefined ? t.canonical_key.trim() : '';
    if (a.length > 0) { return a; }
    return t.number !== undefined ? t.number.trim() : '';
  }

  private taskReasonOf(t: DownloadTaskItem): string {
    const a: string = t.reason !== undefined ? t.reason.trim() : '';
    if (a.length > 0) { return a; }
    return t.error_text !== undefined ? t.error_text.trim() : '';
  }

  private taskActionsOf(t: DownloadTaskItem): string[] {
    const out: string[] = [];
    if (t.can_move_to_backup === true) {
      out.push('move_to_backup');
    }
    if (Array.isArray(t.actions)) {
      for (let i = 0; i < t.actions.length; i++) {
        const a: string = t.actions[i];
        if (out.indexOf(a) < 0) {
          out.push(a);
        }
      }
    }
    return out;
  }

  private stateLabelOf(t: DownloadTaskItem): string {
    if (t.status_label !== undefined && t.status_label.trim().length > 0) {
      return t.status_label.trim();
    }
    const st: string = t.state !== undefined ? t.state.trim() : '';
    const mapped: string | undefined = CARD_STATES[st];
    return mapped !== undefined ? mapped : st;
  }

  private providerLabelOf(t: DownloadTaskItem): string {
    if (t.provider_label !== undefined && t.provider_label.trim().length > 0) {
      return t.provider_label.trim();
    }
    const pid: string = t.provider !== undefined ? t.provider.trim() : '';
    const mapped: string | undefined = CARD_PROVIDERS[pid];
    return mapped !== undefined ? mapped : (pid.length > 0 ? pid : '下载服务');
  }

  private isProblemTask(t: DownloadTaskItem): boolean {
    const st: string = t.state !== undefined ? t.state.trim() : '';
    return st === 'failed' || st === 'needs_review';
  }

  private actionLabel(act: string): string {
    if (act === 'check') { return '核对'; }
    if (act === 'move_to_backup') { return '转备用排队'; }
    if (act === 'dismiss') { return '移除'; }
    if (act === 'pause') { return '暂停'; }
    if (act === 'resume') { return '继续'; }
    if (act === 'cancel') { return '取消'; }
    if (act === 'prioritize') { return '优先'; }
    if (act === 'normalize') { return '恢复顺序'; }
    if (act === 'confirm_arrival' || act === 'mark_arrived') { return '确认入库'; }
    return act;
  }

  aboutToAppear(): void {
    this.load();
  }

  private async load(): Promise<void> {
    this.loading = true;
    try {
      const raw: string = await httpGet(`${Store.I.user}/api/v1/downloads?tab=${this.tab}&limit=60`, Store.I.token);
      const data: DownloadsListResp = JSON.parse(raw) as DownloadsListResp;
      const list: DownloadTaskItem[] = Array.isArray(data.items)
        ? data.items
        : (Array.isArray(data.tasks) ? data.tasks : []);
      this.tasks = list;
      this.tabCounts = data.counts !== undefined ? data.counts : {};
      this.totalCount = data.total !== undefined && data.total > list.length ? data.total : list.length;
    } catch (_err) {
      this.tasks = [];
      this.totalCount = 0;
      this.feedback = '读取下载中心失败，请检查权限或稍后重试';
    } finally {
      this.loading = false;
    }
  }

  private async runTaskAction(t: DownloadTaskItem, action: string): Promise<void> {
    const tid: string = this.taskIdOf(t);
    if (this.busyId.length > 0 || this.batchBusy || tid.length === 0) {
      if (tid.length === 0) { this.feedback = '该任务缺少有效标识，无法执行操作'; }
      return;
    }
    this.busyId = tid;
    this.feedback = '';
    try {
      const rev: number = t.revision !== undefined && t.revision >= 1 ? t.revision : 1;
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/downloads/tasks/${encodeURIComponent(tid)}`,
        Store.I.token,
        JSON.stringify({ action: action, revision: rev })
      );
      const res: ReviewBatchResp = JSON.parse(raw) as ReviewBatchResp;
      if (res.ok === false) {
        this.feedback = res.error || '操作未生效，请刷新后查看最新状态';
      } else {
        this.feedback = `已执行「${this.actionLabel(action)}」`;
      }
      await this.load();
    } catch (_err) {
      this.feedback = '操作未生效，任务状态可能已变化';
      await this.load();
    } finally {
      this.busyId = '';
    }
  }

  private async runReviewBatch(action: string, label: string): Promise<void> {
    if (this.batchBusy || this.busyId.length > 0) { return; }
    this.batchBusy = true;
    this.feedback = '';
    try {
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/downloads/review-batch`,
        Store.I.token,
        JSON.stringify({ action: action })
      );
      const res: ReviewBatchResp = JSON.parse(raw) as ReviewBatchResp;
      const count: number = action === 'move_to_backup'
        ? (res.moved || 0)
        : (action === 'reconcile_owned'
          ? (res.reconciled || res.dismissed || 0)
          : (action === 'confirm_arrivals'
            ? (res.confirmed || 0)
            : (action === 'dismiss_failed' ? (res.dismissed || 0) : (res.rechecked || 0))));
      const skipped: number = res.skipped || 0;
      const failed: number = res.failed || 0;
      if (res.ok === false) {
        this.feedback = res.error || `${label}失败`;
      } else if (count === 0) {
        this.feedback = `${label}：当前无可处理条目（跳过 ${skipped} 条）`;
      } else {
        this.feedback = `${label}完成：成功 ${count} 条${skipped > 0 ? `，跳过 ${skipped} 条` : ''}${failed > 0 ? `，失败 ${failed} 条` : ''}`;
      }
      await this.load();
    } catch (_err) {
      this.feedback = `${label}失败，请检查服务连接或备用配置`;
    } finally {
      this.batchBusy = false;
    }
  }

  build() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        ForEach(['active', 'review', 'completed'], (k: string) => {
          Row({ space: 4 }) {
            Text(k === 'active' ? '进行中' : (k === 'review' ? '失败/待核' : '已完成'))
              .fontSize(12.5)
              .fontWeight(this.tab === k ? FontWeight.Bold : FontWeight.Normal)
              .fontColor(this.tab === k ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            if (k === 'review' && (this.tabCounts['review'] || 0) > 0) {
              Text(`${this.tabCounts['review']}`)
                .fontSize(10.5)
                .fontWeight(FontWeight.Bold)
                .fontColor(this.tab === k ? Theme.ON_ACCENT : '#FF8FA0')
            } else if (k === 'active' && (this.tabCounts['active'] || 0) > 0) {
              Text(`${this.tabCounts['active']}`)
                .fontSize(10.5)
                .fontColor(this.tab === k ? Theme.ON_ACCENT : Theme.TEXT_FAINT)
            }
          }
          .padding({ left: 12, right: 12, top: 6, bottom: 6 })
          .backgroundColor(this.tab === k ? Theme.ACCENT : Theme.CARD)
          .borderRadius(Theme.R_PILL)
          .onClick(() => {
            if (this.tab !== k) {
              this.tab = k;
              this.load();
            }
          })
        }, (k: string) => `dtab-${k}-${this.tab}-${this.tabCounts[k] || 0}`)
        Blank()
        Text('刷新')
          .fontSize(12)
          .fontColor(Theme.ACCENT_INK)
          .onClick(() => { this.load(); })
      }
      .width('100%')

      if (this.tab === 'review' && this.tasks.length > 0) {
        Text(`当前显示 ${this.tasks.length} / 共 ${this.totalCount} 条（批处理作用于全部符合条件的待核对记录）`)
          .fontSize(10.5)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
        Flex({ wrap: FlexWrap.Wrap }) {
          Text('全部重查')
            .fontSize(11.5)
            .fontColor(Theme.TEXT)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.CARD)
            .borderRadius(10)
            .margin({ right: 6, bottom: 6 })
            .onClick(() => { this.runReviewBatch('recheck_all', '全部重查'); })
          Text('核销已入库')
            .fontSize(11.5)
            .fontColor('#9EF0C8')
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor('#2234D399')
            .borderRadius(10)
            .margin({ right: 6, bottom: 6 })
            .onClick(() => { this.runReviewBatch('reconcile_owned', '核销已入库记录'); })
          Text('失败转备用')
            .fontSize(11.5)
            .fontColor('#E6BC7B')
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor('#22E6BC7B')
            .borderRadius(10)
            .margin({ right: 6, bottom: 6 })
            .onClick(() => { this.runReviewBatch('move_to_backup', '失败转备用'); })
          Text('批量确认入库')
            .fontSize(11.5)
            .fontColor('#9EF0C8')
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor('#2234D399')
            .borderRadius(10)
            .margin({ right: 6, bottom: 6 })
            .onClick(() => { this.runReviewBatch('confirm_arrivals', '批量确认入库'); })
          Text('清理全部失败')
            .fontSize(11.5)
            .fontColor('#FF8FA0')
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor('#22FF5252')
            .borderRadius(10)
            .margin({ bottom: 6 })
            .onClick(() => { this.runReviewBatch('dismiss_failed', '清理失败记录'); })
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
                Text(this.taskCodeOf(t).length > 0 ? `${this.taskCodeOf(t)}${t.title ? ' · ' + t.title : ''}` : (t.title || this.taskIdOf(t)))
                  .fontSize(13)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                  .maxLines(1)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                  .layoutWeight(1)
                Text(this.stateLabelOf(t))
                  .fontSize(10.5)
                  .fontColor(this.isProblemTask(t) ? '#FF8FA0' : Theme.TEXT_DIM)
              }
              .width('100%')

              Text(`${this.providerLabelOf(t)}${this.taskReasonOf(t).length > 0 ? ' · ' + this.taskReasonOf(t) : ''}`)
                .fontSize(11)
                .fontColor(this.isProblemTask(t) && this.taskReasonOf(t).length > 0 ? '#FF8FA0' : Theme.TEXT_DIM)
                .maxLines(2)
                .width('100%')

              if (this.tab !== 'completed' && this.taskActionsOf(t).length > 0) {
                Flex({ wrap: FlexWrap.Wrap }) {
                  ForEach(this.taskActionsOf(t), (act: string) => {
                    Text(this.actionLabel(act))
                      .fontSize(11.5)
                      .fontColor(act === 'dismiss' || act === 'cancel' ? '#FF8FA0' : (act === 'move_to_backup' ? '#E6BC7B' : Theme.TEXT))
                      .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                      .backgroundColor(act === 'dismiss' || act === 'cancel' ? '#1FFF5252' : (act === 'move_to_backup' ? '#22E6BC7B' : Theme.BG_RAISED))
                      .borderRadius(8)
                      .margin({ right: 6, bottom: 4 })
                      .onClick(() => { this.runTaskAction(t, act); })
                  }, (act: string) => `${this.taskIdOf(t)}-${act}`)
                }
                .width('100%')
              }
            }
            .width('100%')
            .padding(12)
            .backgroundColor(Theme.CARD)
            .borderRadius(12)
            .border({ width: 0.75, color: Theme.STROKE })
          }, (t: DownloadTaskItem) => `dt-${this.taskIdOf(t)}-${t.revision || 0}-${t.state || ''}`)
        }
        .width('100%')
      }
    }
    .width('100%')
  }
}
