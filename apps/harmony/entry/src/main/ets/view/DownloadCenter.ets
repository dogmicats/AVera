import { ApiClient, DownloadQueuePage, DownloadQueueEntry } from '../common/ApiClient';
import { Store, AccountSession } from '../common/Store';
import { Theme } from '../common/Theme';
import { GlassCapsule } from './GlassKit';

const PAGE_SIZE: number = 24;
class TabDef { id: string; label: string; constructor(id: string, label: string) { this.id = id; this.label = label; } }
const TABS: TabDef[] = [new TabDef('active', '进行中'), new TabDef('review', '失败/待核'), new TabDef('completed', '已入库'), new TabDef('all', '全部')];
const ACTIONS: Record<string, string> = { 'prioritize': '优先', 'pause': '暂停', 'resume': '继续', 'check': '核对原单', 'normalize': '恢复顺序', 'cancel': '取消', 'dismiss': '移除', 'move_to_backup': '转备用排队' };
const STATES: Record<string, string> = {
  'queued': '排队中', 'waiting_login': '等待服务端登录', 'waiting_destination': '等待保存配置', 'waiting_quota': '排队等额度',
  'waiting_space': '等待空间', 'waiting_resource': '等待资源', 'sending': '正在提交', 'submitted': '已提交', 'running': '云端下载中',
  'downloaded': '云端完成待入库', 'needs_review': '待核实', 'failed': '失败', 'completed': '已入库', 'cancelled': '已取消',
};
const EMPTY_TITLE: Record<string, string> = { 'active': '暂无进行中任务', 'review': '暂无待核实任务', 'completed': '暂无已入库记录', 'all': '服务器下载队列为空' };
const ERR_TITLE: Record<string, string> = { 'unauth': '尚未登录服务器', 'forbidden': '暂无查看权限', 'unsupported': '当前服务端暂不支持', 'offline': '暂未连接到服务器', 'failed': '暂时无法获取队列' };
const ERR_HINT: Record<string, string> = {
  'unauth': '请先登录后查看服务器下载队列', 'forbidden': '当前账号无法访问服务器下载中心',
  'unsupported': '升级服务端后即可与手机同步查看队列', 'offline': '请检查网络或服务状态后重试', 'failed': '请稍后下拉或点击刷新重试',
};

function pick(map: Record<string, string>, key: string, fallback: string): string { const v: string | undefined = map[key]; return v !== undefined ? v : fallback; }

function progressPct(item: DownloadQueueEntry): number {
  const p: number = item.progress;
  if (p < 0 || Number.isNaN(p) || !Number.isFinite(p) || item.state === 'completed' || item.state === 'cancelled' || item.state === 'downloaded') { return -1; }
  const v: number = Math.max(0, Math.min(100, Math.round(p)));
  return (item.state === 'running' || v > 0) ? v : -1;
}

@Component
export struct DownloadCenter {
  onClose: () => void = () => {};

  @State tab: string = 'active';
  @State pageOffset: number = 0;
  @State total: number = 0;
  @State dispatchEnabled: boolean = true;
  @State canDownload: boolean = true;
  @State loading: boolean = false;
  @State refreshing: boolean = false;
  @State items: DownloadQueueEntry[] = [];
  @State counts: Record<string, number> = {};
  @State busyIds: string[] = [];
  @State errKind: string = '';
  @State toastMsg: string = '';
  @State confirmTask: DownloadQueueEntry | null = null;

  private boundSession: AccountSession | null = null;
  private confirmSession: AccountSession | null = null;
  private reqSeq: number = 0;
  private alive: boolean = true;
  private toastTimer: number = -1;
  aboutToAppear(): void { this.alive = true; this.resetSession(); void this.load(false); }
  aboutToDisappear(): void { this.alive = false; this.reqSeq += 1; this.clearToast(); }
  private clearToast(): void { if (this.toastTimer >= 0) { clearTimeout(this.toastTimer); this.toastTimer = -1; } }
  private showToast(msg: string): void {
    if (!this.alive) { return; }
    this.clearToast(); this.toastMsg = msg;
    this.toastTimer = setTimeout(() => { if (this.alive) { this.toastMsg = ''; } this.toastTimer = -1; }, 3200);
  }
  private resetSession(): void {
    this.boundSession = Store.I.captureSession(); this.confirmSession = null; this.reqSeq += 1;
    this.tab = 'active'; this.pageOffset = 0; this.total = 0; this.dispatchEnabled = true; this.canDownload = true;
    this.loading = false; this.refreshing = false; this.items = []; this.counts = {}; this.busyIds = [];
    this.errKind = ''; this.confirmTask = null; this.toastMsg = ''; this.clearToast();
  }
  private ensureSession(): AccountSession {
    if (this.boundSession === null || !Store.I.isSessionCurrent(this.boundSession)) { this.resetSession(); }
    return this.boundSession as AccountSession;
  }
  private isBusy(id: string): boolean { return this.busyIds.indexOf(id) >= 0; }
  private tabCount(id: string): number { const v: number | undefined = this.counts[id]; return v !== undefined && v > 0 ? v : 0; }
  private filterActions(actions: string[]): string[] {
    const out: string[] = [];
    if (!Array.isArray(actions)) { return out; }
    for (let i = 0; i < actions.length; i++) { if (pick(ACTIONS, actions[i], '').length > 0) { out.push(actions[i]); } }
    return out;
  }

  private classifyError(e: Object): string {
    const s: string = (e instanceof Error ? e.message : `${e}`).toLowerCase();
    if (/\b401\b/.test(s) || s.indexOf('unauthorized') >= 0) { return 'unauth'; }
    if (/\b403\b/.test(s) || s.indexOf('forbidden') >= 0) { return 'forbidden'; }
    if (/\b(404|405|501)\b/.test(s) || s.indexOf('not found') >= 0 || s.indexOf('syntaxerror') >= 0 || s.indexOf('unexpected token') >= 0) { return 'unsupported'; }
    if (s.indexOf('network') >= 0 || s.indexOf('timeout') >= 0 || s.indexOf('timed out') >= 0 ||
      s.indexOf('socket') >= 0 || s.indexOf('connect') >= 0 || s.indexOf('offline') >= 0 || s.indexOf('23000') >= 0) { return 'offline'; }
    return 'failed';
  }

  private async load(silent: boolean): Promise<void> {
    const bound: AccountSession = this.ensureSession();
    const seq: number = ++this.reqSeq;
    if (!silent) { this.loading = true; this.errKind = ''; }
    try {
      const page: DownloadQueuePage = await ApiClient.downloadQueue(this.tab, this.pageOffset, PAGE_SIZE);
      if (!this.alive || seq !== this.reqSeq) { return; }
      if (!Store.I.isSessionCurrent(bound)) { this.resetSession(); void this.load(false); return; }
      if (!page || !Array.isArray(page.items)) { this.items = []; this.errKind = 'unsupported'; return; }
      const nextTotal: number = typeof page.total === 'number' && page.total >= 0 ? page.total : page.items.length;
      if (page.items.length === 0 && this.pageOffset > 0 && nextTotal > 0 && this.pageOffset >= nextTotal) {
        this.pageOffset = Math.floor((nextTotal - 1) / PAGE_SIZE) * PAGE_SIZE; await this.load(true); return;
      }
      this.items = page.items; this.counts = page.counts ? page.counts : {}; this.total = nextTotal;
      this.dispatchEnabled = page.dispatch_enabled !== false; this.canDownload = page.can_download !== false; this.errKind = '';
    } catch (e) {
      if (!this.alive || seq !== this.reqSeq) { return; }
      if (!Store.I.isSessionCurrent(bound)) { this.resetSession(); void this.load(false); return; }
      this.errKind = this.classifyError(e);
    } finally {
      if (this.alive && seq === this.reqSeq && Store.I.isSessionCurrent(bound)) { this.loading = false; this.refreshing = false; }
    }
  }

  private onTapAction(task: DownloadQueueEntry, action: string): void {
    if (this.boundSession === null || !Store.I.isSessionCurrent(this.boundSession)) { this.resetSession(); void this.load(false); return; }
    if (this.isBusy(task.task_id)) { return; }
    if (action === 'cancel') { this.confirmTask = task; this.confirmSession = this.boundSession; return; }
    void this.submitAction(task, action, this.boundSession);
  }

  private async submitAction(task: DownloadQueueEntry, action: string, bound: AccountSession): Promise<void> {
    if (!Store.I.isSessionCurrent(bound)) { this.resetSession(); void this.load(false); return; }
    const id: string = task.task_id;
    if (id.length === 0 || this.isBusy(id)) { return; }
    this.busyIds = this.busyIds.concat([id]);
    try {
      await ApiClient.changeDownload(id, action, task.revision);
      if (!this.alive) { return; }
      if (!Store.I.isSessionCurrent(bound)) { this.resetSession(); void this.load(false); return; }
      await this.load(true);
    } catch (e) {
      if (!this.alive) { return; }
      if (!Store.I.isSessionCurrent(bound)) { this.resetSession(); void this.load(false); return; }
      const k: string = this.classifyError(e);
      this.showToast(k === 'unauth' ? '登录状态已失效，请重新登录' : k === 'offline' ? '网络暂不可用，正在刷新核实' : '操作未确认，正在刷新核实');
      await this.load(true);
    } finally {
      if (this.alive && Store.I.isSessionCurrent(bound)) { this.busyIds = this.busyIds.filter((x: string): boolean => x !== id); }
    }
  }

  private selectTab(next: string): void {
    this.ensureSession();
    if (this.tab === next && this.errKind.length === 0) { return; }
    this.tab = next; this.pageOffset = 0; void this.load(false);
  }
  private goPage(next: number): void {
    this.ensureSession();
    if (this.loading || next < 0 || next === this.pageOffset) { return; }
    this.pageOffset = next; void this.load(false);
  }
  private pillBg(s: string): ResourceColor {
    if (s === 'completed') { return Theme.ACCENT; }
    return (s === 'downloaded' || s === 'submitted' || s === 'running' || s === 'sending') ? Theme.BG_RAISED : Theme.BG;
  }
  private pillFg(s: string): ResourceColor {
    if (s === 'completed') { return Theme.BG; }
    if (s === 'downloaded' || s === 'needs_review' || s === 'failed') { return Theme.ACCENT; }
    if (s === 'submitted' || s === 'running' || s === 'sending') { return Theme.TEXT; }
    return s === 'cancelled' ? Theme.TEXT_FAINT : Theme.TEXT_DIM;
  }

  @Builder
  private Pill(text: string, bg: ResourceColor, fg: ResourceColor, border: ResourceColor, bordered: boolean) {
    Text(text).fontSize(11).fontColor(fg).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
      .padding({ left: 8, right: 8, top: 3, bottom: 3 }).backgroundColor(bg).borderRadius(6)
      .borderWidth(bordered ? 1 : 0).borderColor(border).margin({ right: 6, bottom: 6 })
  }

  @Builder
  private TaskCard(item: DownloadQueueEntry) {
    Column({ space: 8 }) {
      Text(item.title && item.title.trim().length > 0 ? item.title.trim() : '未命名任务')
        .fontSize(14).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
      Flex({ wrap: FlexWrap.Wrap }) {
        this.Pill(pick(STATES, item.state, '处理中'), this.pillBg(item.state), this.pillFg(item.state),
          (item.state === 'downloaded' || item.state === 'needs_review' || item.state === 'failed') ? Theme.ACCENT : Theme.TEXT_FAINT, item.state !== 'completed')
        if (item.paused) { this.Pill('已暂停', Theme.BG, Theme.TEXT_DIM, Theme.TEXT_FAINT, true) }
        if (item.migration_hold) { this.Pill('已冻结', Theme.BG_RAISED, Theme.TEXT_DIM, Theme.TEXT_FAINT, true) }
      }.width('100%')
      if (progressPct(item) >= 0) {
        Row({ space: 8 }) {
          Progress({ value: progressPct(item), total: 100, type: ProgressType.Linear }).color(Theme.ACCENT).backgroundColor(Theme.BG_RAISED).style({ strokeWidth: 4 }).layoutWeight(1)
          Text(`${progressPct(item)}%`).fontSize(11).fontColor(Theme.TEXT_DIM)
        }.width('100%')
      }
      if (this.filterActions(item.actions).length > 0) {
        Flex({ wrap: FlexWrap.Wrap }) {
          ForEach(this.filterActions(item.actions), (act: string) => {
            Row() {
              GlassCapsule({ label: pick(ACTIONS, act, ''), active: act === 'prioritize' || act === 'resume' || act === 'check', onTap: () => { this.onTapAction(item, act); } })
            }.opacity(this.isBusy(item.task_id) ? 0.45 : 1).enabled(!this.isBusy(item.task_id)).margin({ right: 8, bottom: 6 })
          }, (act: string) => `${item.task_id}_${act}_${this.isBusy(item.task_id) ? '1' : '0'}`)
        }.width('100%')
      }
    }.width('100%').padding(12).backgroundColor(Theme.CARD).borderRadius(12)
  }

  @Builder
  private NoticeView(title: string, hint: string, canRetry: boolean) {
    Scroll() {
      Column({ space: 8 }) {
        Text(title).fontSize(15).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT).textAlign(TextAlign.Center)
        Text(hint).fontSize(12).fontColor(Theme.TEXT_DIM).textAlign(TextAlign.Center)
        if (canRetry) {
          Row() { GlassCapsule({ label: '刷新', active: false, onTap: () => { if (!this.loading) { void this.load(false); } } }) }
            .opacity(this.loading ? 0.45 : 1).enabled(!this.loading).margin({ top: 8 })
        }
      }.width('100%').padding({ left: 24, right: 24, top: 72, bottom: 24 + Theme.pageBottomSafe() }).alignItems(HorizontalAlign.Center)
    }.width('100%').layoutWeight(1).edgeEffect(EdgeEffect.Spring)
  }

  build() {
    Stack() {
      Column() {
        Row({ space: 8 }) {
          GlassCapsule({ label: '返回', active: false, onTap: () => { this.onClose(); } })
          Text('服务器下载').fontSize(16).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).layoutWeight(1)
          Row() { GlassCapsule({ label: '刷新', active: false, onTap: () => { if (!this.loading) { void this.load(false); } } }) }
            .opacity(this.loading ? 0.45 : 1).enabled(!this.loading)
        }.width('100%').padding({ left: 12, right: 12, top: 8, bottom: 6 }).alignItems(VerticalAlign.Center)

        if (this.errKind !== 'unauth' && this.errKind !== 'forbidden' && this.errKind !== 'unsupported') {
          Scroll() {
            Row({ space: 8 }) {
              ForEach(TABS, (t: TabDef) => {
                GlassCapsule({ label: this.tabCount(t.id) > 0 ? `${t.label} ${this.tabCount(t.id)}` : t.label, active: this.tab === t.id, onTap: () => { this.selectTab(t.id); } })
              }, (t: TabDef) => `${t.id}_${this.tab === t.id ? '1' : '0'}_${this.tabCount(t.id)}`)
            }.padding({ left: 12, right: 12, top: 4, bottom: 8 })
          }.scrollable(ScrollDirection.Horizontal).scrollBar(BarState.Off).width('100%')
        }

        if (this.errKind.length === 0 && ((!this.dispatchEnabled && this.canDownload) || (!this.canDownload && this.items.length > 0))) {
          Text(!this.canDownload ? '当前账号仅可查看服务器队列状态' : '服务端暂缓派发，队列将等待恢复后执行')
            .fontSize(12).fontColor(Theme.TEXT_DIM).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%').padding({ left: 12, right: 12, top: 6, bottom: 6 }).backgroundColor(Theme.BG_RAISED)
        }

        if (this.toastMsg.length > 0) {
          Text(this.toastMsg).fontSize(12).fontColor(Theme.BG).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%').padding({ left: 12, right: 12, top: 6, bottom: 6 }).backgroundColor(Theme.ACCENT)
        }

        Refresh({ refreshing: $$this.refreshing }) {
          Column() {
            if (this.loading && this.items.length === 0) {
              Column() { LoadingProgress().width(28).height(28).color(Theme.ACCENT) }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
            } else if (this.errKind.length > 0) {
              this.NoticeView(pick(ERR_TITLE, this.errKind, '暂时无法获取队列'), pick(ERR_HINT, this.errKind, '请稍后下拉或点击刷新重试'), this.errKind !== 'unauth')
            } else if (this.items.length === 0) {
              if (!this.canDownload) { this.NoticeView('暂无使用权限', '当前账号未开通服务器下载管理', false) }
              else { this.NoticeView(pick(EMPTY_TITLE, this.tab, '服务器下载队列为空'), '与本机离线缓存分开，仅显示服务端队列', true) }
            } else {
              List({ space: 10 }) {
                ForEach(this.items, (item: DownloadQueueEntry) => { ListItem() { this.TaskCard(item) } }, (item: DownloadQueueEntry) =>
                  `${item.task_id}_${item.revision}_${item.state}_${item.paused ? '1' : '0'}_${item.migration_hold ? '1' : '0'}_${item.progress}_${this.filterActions(item.actions).join(',')}_${this.isBusy(item.task_id) ? 'b' : 'i'}`)
              }.width('100%').layoutWeight(1).edgeEffect(EdgeEffect.Spring)
                .padding({ left: 12, right: 12, top: 6, bottom: (this.total > PAGE_SIZE || this.pageOffset > 0) ? 12 : 16 + Theme.pageBottomSafe() })
            }
          }.width('100%').height('100%')
        }.onRefreshing(() => { this.refreshing = true; void this.load(true); }).layoutWeight(1).width('100%')

        if (this.errKind.length === 0 && (this.total > PAGE_SIZE || this.pageOffset > 0)) {
          Row({ space: 8 }) {
            Row() { GlassCapsule({ label: '上一页', active: false, onTap: () => { this.goPage(Math.max(0, this.pageOffset - PAGE_SIZE)); } }) }
              .opacity(this.pageOffset > 0 && !this.loading ? 1 : 0.45).enabled(this.pageOffset > 0 && !this.loading)
            Text(`${Math.floor(this.pageOffset / PAGE_SIZE) + 1} / ${Math.max(1, Math.ceil(this.total / PAGE_SIZE))} 页`)
              .fontSize(12).fontColor(Theme.TEXT_DIM).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).textAlign(TextAlign.Center).layoutWeight(1)
            Row() { GlassCapsule({ label: '下一页', active: false, onTap: () => { this.goPage(this.pageOffset + PAGE_SIZE); } }) }
              .opacity(this.pageOffset + PAGE_SIZE < this.total && !this.loading ? 1 : 0.45).enabled(this.pageOffset + PAGE_SIZE < this.total && !this.loading)
          }.width('100%').padding({ left: 12, right: 12, top: 8, bottom: 8 + Theme.pageBottomSafe() }).backgroundColor(Theme.BG_RAISED).alignItems(VerticalAlign.Center)
        }
      }.width('100%').height('100%')

      if (this.confirmTask !== null) {
        Stack() {
          Column().width('100%').height('100%').backgroundColor(Theme.BG).opacity(0.75).onClick(() => { this.confirmTask = null; this.confirmSession = null; })
          Column({ space: 12 }) {
            Text('确认取消任务？').fontSize(16).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT).width('100%')
            Text('取消后将停止该项服务器下载，最终状态以服务端为准。').fontSize(13).fontColor(Theme.TEXT_DIM).width('100%')
            Row({ space: 10 }) {
              Blank()
              GlassCapsule({ label: '暂不', active: false, onTap: () => { this.confirmTask = null; this.confirmSession = null; } })
              GlassCapsule({ label: '确认取消', active: true, onTap: () => {
                const target: DownloadQueueEntry | null = this.confirmTask; const snap: AccountSession | null = this.confirmSession;
                this.confirmTask = null; this.confirmSession = null;
                if (target !== null && snap !== null) { void this.submitAction(target, 'cancel', snap); }
              } })
            }.width('100%')
          }.width('86%').constraintSize({ maxWidth: 340 }).padding(16).backgroundColor(Theme.CARD).borderRadius(14)
        }.width('100%').height('100%')
      }
    }.width('100%').height('100%').backgroundColor(Theme.BG).onVisibleAreaChange([0.0, 1.0], (isVisible: boolean, _ratio: number) => {
      if (isVisible && this.boundSession !== null && !Store.I.isSessionCurrent(this.boundSession)) { this.resetSession(); void this.load(false); }
    })
  }
}
