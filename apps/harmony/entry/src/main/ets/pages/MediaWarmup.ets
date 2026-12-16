import { httpGet, httpPost } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';

interface CoverLane {
  paused?: boolean;
  running?: boolean;
  done?: number;
  failed?: boolean;
  updated?: number;
}

interface PortraitLane {
  paused?: boolean;
  failed?: boolean;
  updated?: number;
}

interface PhotoLane {
  paused?: boolean;
  running?: boolean;
  done?: number;
  total?: number;
  failed?: boolean;
  updated?: number;
}

interface CreatorLane {
  paused?: boolean;
  pending?: number;
}

interface VisionLane {
  paused?: boolean;
  running?: boolean;
  automatic?: boolean;
  done?: number;
  total?: number;
}

interface WarmupLanes {
  covers?: CoverLane;
  portraits?: PortraitLane;
  photos?: PhotoLane;
  creators?: CreatorLane;
  vision?: VisionLane;
}

interface PortraitJob {
  name?: string;
  state?: string;
  message?: string;
  actor_id?: number;
  updated?: number;
  auto?: boolean;
  checked?: number;
  frames?: number;
}

interface WarmupResp {
  ok?: boolean;
  error?: string;
  message?: string;
  detail?: string;
  scheduled?: boolean;
  lanes?: WarmupLanes;
  jobs?: PortraitJob[];
}

interface PortraitTaskResp {
  ok?: boolean;
  state?: string;
  message?: string;
  error?: string;
  detail?: string;
  actor_id?: number;
  updated?: number;
  auto?: boolean;
  checked?: number;
  frames?: number;
}

interface WarmupLaneReq {
  lane: string;
  paused: boolean;
}

interface PortraitTaskReq {
  action: string;
}

interface PortraitRetryReq {
  background: boolean;
  regenerate: boolean;
}

interface BadgeStyle {
  text: string;
  color: string;
  bg: string;
}

interface LaneView {
  key: string;
  title: string;
  badge: BadgeStyle;
  detail: string;
  sub: string;
  hasFailed: boolean;
  canToggle: boolean;
  paused: boolean;
}

const DEFAULT_JOB_LIMIT: number = 5;
const REQ_TIMEOUT_MS: number = 8000;

@Component
export struct MediaWarmup {
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('averaUserName') @Watch('syncIdentity') accountName: string = '';
  @StorageProp('averaIsAdmin') @Watch('syncIdentity') adminRole: boolean = false;

  @State isAdminNow: boolean = false;
  @State expanded: boolean = false;
  @State loadedOnce: boolean = false;
  @State loading: boolean = false;
  @State actingKey: string = '';
  @State data: WarmupResp | null = null;
  @State errorText: string = '';
  @State private jobNoticeActor: number = 0;
  @State noticeText: string = '';
  @State lastLoadedAt: number = 0;
  @State showAllJobs: boolean = false;
  @State expandedReasonId: string = '';

  private alive: boolean = false;
  private reqSeq: number = 0;
  private boundSession: AccountSession = Store.I.captureSession();

  aboutToAppear(): void {
    this.alive = true;
    this.syncIdentity();
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.reqSeq += 1;
  }

  private serverBase(): string {
    let base: string = Store.I.user ? Store.I.user.trim() : '';
    while (base.length > 0 && base.charAt(base.length - 1) === '/') {
      base = base.substring(0, base.length - 1);
    }
    return base;
  }

  private clearUserData(): void {
    this.reqSeq += 1;
    this.expanded = false;
    this.loadedOnce = false;
    this.loading = false;
    this.actingKey = '';
    this.data = null;
    this.errorText = '';
    this.jobNoticeActor = 0;
    this.noticeText = '';
    this.lastLoadedAt = 0;
    this.showAllJobs = false;
    this.expandedReasonId = '';
  }

  private syncIdentity(): void {
    if (!this.alive) {
      return;
    }
    const admin: boolean = Store.I.me !== undefined && Store.I.isAdmin();
    if (!Store.I.isSessionCurrent(this.boundSession) || !admin) {
      this.boundSession = Store.I.captureSession();
      this.clearUserData();
    }
    this.isAdminNow = admin;
  }

  private isBusy(): boolean {
    return this.loading || this.actingKey.length > 0;
  }

  private cardBg(): string {
    return Theme.CARD;
  }

  private raisedBg(): string {
    return Theme.BG_RAISED;
  }

  private cardHiBg(): string {
    return Theme.CARD_HI;
  }

  private accentInk(): string {
    return Theme.ACCENT_INK;
  }

  private accentSoftBg(): string {
    return Theme.ACCENT_SOFT;
  }

  private pad2(n: number): string {
    return n < 10 ? `0${n}` : `${n}`;
  }

  private formatUnixTime(sec: number | undefined): string {
    if (sec === undefined || sec <= 0 || Number.isNaN(sec)) {
      return '';
    }
    const ms: number = sec > 100000000000 ? sec : sec * 1000;
    const now: number = Date.now();
    const diff: number = Math.floor((now - ms) / 1000);
    if (diff >= 0 && diff < 60) {
      return '刚刚';
    }
    if (diff >= 60 && diff < 3600) {
      return `${Math.floor(diff / 60)}分钟前`;
    }
    const d: Date = new Date(ms);
    const t: Date = new Date(now);
    const hm: string = `${this.pad2(d.getHours())}:${this.pad2(d.getMinutes())}`;
    if (d.getFullYear() === t.getFullYear() && d.getMonth() === t.getMonth() && d.getDate() === t.getDate()) {
      return hm;
    }
    return `${this.pad2(d.getMonth() + 1)}-${this.pad2(d.getDate())} ${hm}`;
  }

  private friendlyError(raw: string, fallback: string): string {
    const trimmed: string = raw ? raw.trim() : '';
    const lower: string = trimmed.toLowerCase();
    if (lower.indexOf('403') >= 0 || lower.indexOf('forbidden') >= 0 ||
      lower.indexOf('admin') >= 0 || lower.indexOf('权限') >= 0) {
      return '当前账号无预热管理权限，原有数据已保留';
    }
    if (lower.indexOf('401') >= 0 || lower.indexOf('unauthorized') >= 0 ||
      lower.indexOf('token') >= 0 || lower.indexOf('登录') >= 0) {
      return '登录状态已失效，请重新登录后再试';
    }
    if (lower.indexOf('timeout') >= 0 || lower.indexOf('timed out') >= 0 || lower.indexOf('超时') >= 0) {
      return '请求超时，请检查网络连接后重试';
    }
    if (lower.indexOf('network') >= 0 || lower.indexOf('connect') >= 0 ||
      lower.indexOf('refused') >= 0 || lower.indexOf('socket') >= 0 ||
      lower.indexOf('dns') >= 0 || lower.indexOf('http') >= 0) {
      return '无法连接服务器，已保留原有显示数据';
    }
    return fallback;
  }

  private respError(msg?: string, err?: string, detail?: string): string {
    if (msg && msg.trim().length > 0) {
      return msg.trim();
    }
    if (err && err.trim().length > 0) {
      return err.trim();
    }
    if (detail && detail.trim().length > 0) {
      return detail.trim();
    }
    return '';
  }

  private checkReady(): boolean {
    if (this.serverBase().length === 0) {
      this.errorText = '未配置服务地址，暂无法连接';
      return false;
    }
    if (!Store.I.token || Store.I.token.length === 0) {
      this.errorText = '请先登录管理员账号后再试';
      return false;
    }
    return true;
  }

  private canKeepResponse(seq: number, reqSession: AccountSession): boolean {
    if (!this.alive) {
      return false;
    }
    if (!Store.I.isSessionCurrent(reqSession)) {
      this.syncIdentity();
      return false;
    }
    if (this.reqSeq !== seq) {
      return false;
    }
    if (Store.I.me === undefined || !Store.I.isAdmin()) {
      this.syncIdentity();
      return false;
    }
    return true;
  }

  private onToggleExpand(): void {
    this.syncIdentity();
    if (!this.isAdminNow) {
      return;
    }
    this.expanded = !this.expanded;
    if (this.expanded && !this.loadedOnce && !this.isBusy()) {
      this.loadWarmup(false);
    }
  }

  private onRefreshTap(): void {
    this.syncIdentity();
    if (!this.isAdminNow || this.isBusy()) {
      return;
    }
    this.loadWarmup(true);
  }

  private async loadWarmup(clearNotice: boolean): Promise<void> {
    this.syncIdentity();
    if (!this.alive || !this.isAdminNow || this.isBusy() || !this.checkReady()) {
      return;
    }
    const seq: number = ++this.reqSeq;
    const reqSession: AccountSession = this.boundSession;
    this.loading = true;
    this.jobNoticeActor = 0;
    this.errorText = '';
    if (clearNotice) {
      this.noticeText = '';
    }
    await this.fetchWarmupWithGuard(seq, reqSession);
  }

  private async fetchWarmupWithGuard(seq: number, reqSession: AccountSession): Promise<void> {
    try {
      const raw: string = await httpGet(this.serverBase() + '/api/user/warmup', Store.I.token, REQ_TIMEOUT_MS);
      if (!this.canKeepResponse(seq, reqSession)) {
        return;
      }
      const parsed: WarmupResp | null = raw && raw.trim().length > 0 ? JSON.parse(raw) as WarmupResp : null;
      if (!parsed || parsed.ok !== true) {
        const srvMsg: string = parsed ? this.respError(parsed.message, parsed.error, parsed.detail) : '服务返回为空';
        this.errorText = this.friendlyError(srvMsg, '获取预热状态失败，原有数据已保留');
        this.loading = false;
        return;
      }
      this.data = parsed;
      this.loadedOnce = true;
      this.lastLoadedAt = Math.floor(Date.now() / 1000);
      this.errorText = '';
      if (this.jobNoticeActor > 0) {
        for (const row of this.allJobs()) {
          if (row.actor_id === this.jobNoticeActor) {
            this.noticeText = `${this.jobDisplayName(row)} · ${this.jobStateLabel(row.state)}`;
            break;
          }
        }
      }
      this.loading = false;
    } catch (e) {
      if (!this.canKeepResponse(seq, reqSession)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = this.friendlyError(errMsg, '获取预热状态失败，原有数据已保留');
      this.loading = false;
    }
  }

  private laneTitle(key: string): string {
    if (key === 'covers') {
      return '动态封面';
    }
    if (key === 'portraits') {
      return '演员动态肖像';
    }
    if (key === 'photos') {
      return '演员写真';
    }
    if (key === 'creators') {
      return '创作者图片';
    }
    return '剧照找图';
  }

  private lanePausedFrom(lanes: WarmupLanes | undefined, key: string, fallback: boolean): boolean {
    if (!lanes) {
      return fallback;
    }
    if (key === 'covers' && lanes.covers !== undefined) {
      return lanes.covers.paused === true;
    }
    if (key === 'portraits' && lanes.portraits !== undefined) {
      return lanes.portraits.paused === true;
    }
    if (key === 'photos' && lanes.photos !== undefined) {
      return lanes.photos.paused === true;
    }
    if (key === 'creators' && lanes.creators !== undefined) {
      return lanes.creators.paused === true;
    }
    return fallback;
  }

  private async onToggleLane(laneKey: string, currentlyPaused: boolean): Promise<void> {
    this.syncIdentity();
    if (!this.alive || !this.isAdminNow || this.isBusy() || !this.checkReady()) {
      return;
    }
    if (laneKey !== 'covers' && laneKey !== 'portraits' && laneKey !== 'photos' && laneKey !== 'creators') {
      return;
    }
    const nextPaused: boolean = !currentlyPaused;
    const seq: number = ++this.reqSeq;
    const reqSession: AccountSession = this.boundSession;
    this.actingKey = `lane:${laneKey}`;
    this.errorText = '';
    this.jobNoticeActor = 0;
    this.noticeText = '';

    try {
      const payload: WarmupLaneReq = { lane: laneKey, paused: nextPaused };
      const raw: string = await httpPost(
        this.serverBase() + '/api/user/warmup',
        Store.I.token,
        JSON.stringify(payload),
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepResponse(seq, reqSession)) {
        return;
      }
      const parsed: WarmupResp | null = raw && raw.trim().length > 0 ? JSON.parse(raw) as WarmupResp : null;
      if (!parsed || parsed.ok !== true) {
        const srvMsg: string = parsed ? this.respError(parsed.message, parsed.error, parsed.detail) : '服务返回为空';
        this.errorText = this.friendlyError(srvMsg, '切换自动任务状态失败，原有数据已保留');
        this.actingKey = '';
        return;
      }
      const actualPaused: boolean = this.lanePausedFrom(parsed.lanes, laneKey, currentlyPaused);
      if (actualPaused !== nextPaused) {
        this.errorText = '暂时无法确认预热设置，请刷新查看。';
        this.actingKey = '';
        return;
      }
      const name: string = this.laneTitle(laneKey);
      this.noticeText = actualPaused
        ? `${name}自动任务已暂停（运行中的任务会在本轮结束后停止）`
        : `${name}自动任务已恢复`;
      if (parsed.lanes !== undefined) {
        this.data = parsed;
        this.loadedOnce = true;
        this.lastLoadedAt = Math.floor(Date.now() / 1000);
        this.actingKey = '';
      } else {
        this.loading = true;
        this.actingKey = '';
        await this.fetchWarmupWithGuard(seq, reqSession);
      }
    } catch (e) {
      if (!this.canKeepResponse(seq, reqSession)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = this.friendlyError(errMsg, '切换自动任务状态失败，原有数据已保留');
      this.actingKey = '';
    }
  }

  private patchLocalJob(targetJob: PortraitJob, task: PortraitTaskResp): void {
    const cur: WarmupResp | null = this.data;
    if (!cur || !cur.jobs || !Array.isArray(cur.jobs)) {
      return;
    }
    const nextJobs: PortraitJob[] = [];
    for (let i: number = 0; i < cur.jobs.length; i++) {
      const item: PortraitJob = cur.jobs[i];
      if (item.actor_id === targetJob.actor_id) {
        if (task.state === 'idle') {
          continue;
        }
        const patched: PortraitJob = {
          name: item.name,
          state: task.state !== undefined ? task.state : item.state,
          message: task.message !== undefined ? task.message : item.message,
          actor_id: task.actor_id !== undefined ? task.actor_id : item.actor_id,
          updated: task.updated !== undefined ? task.updated : item.updated,
          auto: task.auto !== undefined ? task.auto : item.auto,
          checked: task.checked !== undefined ? task.checked : item.checked,
          frames: task.frames !== undefined ? task.frames : item.frames
        };
        nextJobs.push(patched);
      } else {
        nextJobs.push(item);
      }
    }
    const nextData: WarmupResp = {
      ok: cur.ok,
      scheduled: cur.scheduled,
      lanes: cur.lanes,
      jobs: nextJobs
    };
    this.data = nextData;
  }

  private async onJobAction(job: PortraitJob, action: string): Promise<void> {
    this.syncIdentity();
    if (!this.alive || !this.isAdminNow || this.isBusy() || !this.checkReady()) {
      return;
    }
    if (job.actor_id === undefined || job.actor_id <= 0) {
      return;
    }
    if (action === 'retry' && !this.canRetryJob(job)) {
      return;
    }
    const actorId: number = job.actor_id;
    const seq: number = ++this.reqSeq;
    const reqSession: AccountSession = this.boundSession;
    this.actingKey = `job:${actorId}:${action}`;
    this.errorText = '';
    this.jobNoticeActor = actorId;
    this.noticeText = '';

    try {
      let url: string = `${this.serverBase()}/api/user/actors/${actorId}/live-portrait/task`;
      let body: string = '';
      if (action === 'retry') {
        const retryPayload: PortraitRetryReq = { background: true, regenerate: false };
        url = `${this.serverBase()}/api/user/actors/${actorId}/live-portrait`;
        body = JSON.stringify(retryPayload);
      } else {
        const payload: PortraitTaskReq = { action: action };
        body = JSON.stringify(payload);
      }
      const raw: string = await httpPost(url, Store.I.token, body, REQ_TIMEOUT_MS);
      if (!this.canKeepResponse(seq, reqSession)) {
        return;
      }
      const parsed: PortraitTaskResp | null = raw && raw.trim().length > 0 ? JSON.parse(raw) as PortraitTaskResp : null;
      if (parsed?.state === 'full') {
        this.errorText = '制作队列已满，未加入新任务。可以先处理排队中的任务。';
        this.actingKey = '';
        return;
      }
      if (!parsed || parsed.ok !== true) {
        const srvMsg: string = parsed ? this.respError(parsed.message, parsed.error, parsed.detail) : '服务返回为空';
        this.errorText = this.friendlyError(srvMsg, '操作制作任务失败，原有数据已保留');
        this.actingKey = '';
        return;
      }
      const accepted: boolean = parsed.state === 'pending' || parsed.state === 'running' ||
        parsed.state === 'paused' || parsed.state === 'ready';
      if (!parsed.state || (parsed.actor_id !== undefined && parsed.actor_id !== actorId) ||
        (action === 'retry' && (!accepted || parsed.actor_id !== actorId))) {
        this.errorText = '暂时无法确认任务状态，请刷新查看。';
        this.actingKey = '';
        return;
      }
      const who: string = this.jobDisplayName(job);
      const stLabel: string = this.jobStateLabel(parsed.state);
      this.noticeText = `${who} · ${stLabel}`;
      this.patchLocalJob(job, parsed);
      this.loading = true;
      this.actingKey = '';
      await this.fetchWarmupWithGuard(seq, reqSession);
    } catch (e) {
      if (!this.canKeepResponse(seq, reqSession)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = this.friendlyError(errMsg, '操作制作任务失败，原有数据已保留');
      this.actingKey = '';
    }
  }

  private laneBadge(paused: boolean, active: boolean, scheduled: boolean, activeLabel: string, idleLabel: string): BadgeStyle {
    if (paused && active) {
      return { text: '本轮后暂停', color: Theme.GOLD, bg: Theme.alphaOf(Theme.GOLD, 0.16) };
    }
    if (paused) {
      return { text: '自动已暂停', color: Theme.TEXT_DIM, bg: this.cardHiBg() };
    }
    if (active) {
      return { text: activeLabel, color: this.accentInk(), bg: this.accentSoftBg() };
    }
    if (!scheduled) {
      return { text: '总调度关闭', color: Theme.TEXT_DIM, bg: this.cardHiBg() };
    }
    return { text: idleLabel, color: Theme.TEXT_DIM, bg: this.cardHiBg() };
  }

  private emptyLaneView(key: string): LaneView {
    const badge: BadgeStyle = { text: '暂无数据', color: Theme.TEXT_DIM, bg: this.cardHiBg() };
    return {
      key: key,
      title: this.laneTitle(key),
      badge: badge,
      detail: '服务端未返回该项状态',
      sub: key === 'vision' ? '开关请在视觉引擎设置处调整，此处仅显示状态' : '',
      hasFailed: false,
      canToggle: false,
      paused: false
    };
  }

  private laneView(key: string): LaneView {
    const resp: WarmupResp | null = this.data;
    const scheduled: boolean = resp !== null && resp.scheduled === true;
    const lanes: WarmupLanes | undefined = resp !== null ? resp.lanes : undefined;

    if (key === 'covers') {
      const lane: CoverLane | undefined = lanes ? lanes.covers : undefined;
      if (!lane) {
        return this.emptyLaneView(key);
      }
      const paused: boolean = lane.paused === true;
      const running: boolean = lane.running === true;
      let detail: string = running
        ? (paused ? '本轮结束后暂停' : '正在处理本轮动态封面')
        : (paused ? '自动任务已暂停，手工不受影响' : (scheduled ? '当前空闲' : '自动调度关闭，手工仍可用'));
      if (lane.done !== undefined && lane.done > 0) {
        detail = `${detail} · 本轮已处理 ${lane.done} 项`;
      }
      const upd: string = this.formatUnixTime(lane.updated);
      return {
        key: key,
        title: '动态封面',
        badge: this.laneBadge(paused, running, scheduled, '运行中', '自动空闲'),
        detail: detail,
        sub: upd.length > 0 ? `最近更新：${upd}` : '',
        hasFailed: lane.failed === true,
        canToggle: true,
        paused: paused
      };
    }

    if (key === 'portraits') {
      const lane: PortraitLane | undefined = lanes ? lanes.portraits : undefined;
      if (!lane) {
        return this.emptyLaneView(key);
      }
      const paused: boolean = lane.paused === true;
      const badge: BadgeStyle = paused
        ? { text: '自动已暂停', color: Theme.TEXT_DIM, bg: this.cardHiBg() }
        : (scheduled
          ? { text: '自动已启用', color: this.accentInk(), bg: this.accentSoftBg() }
          : { text: '总调度关闭', color: Theme.TEXT_DIM, bg: this.cardHiBg() });
      const detail: string = paused
        ? '自动制作已暂停，已运行任务会等本轮结束后停'
        : (scheduled ? '按调度自动预热，具体任务见下方制作记录' : '自动调度关闭，手动制作仍可用');
      const upd: string = this.formatUnixTime(lane.updated);
      return {
        key: key,
        title: '演员动态肖像',
        badge: badge,
        detail: detail,
        sub: upd.length > 0 ? `最近更新：${upd}` : '',
        hasFailed: lane.failed === true,
        canToggle: true,
        paused: paused
      };
    }

    if (key === 'photos') {
      const lane: PhotoLane | undefined = lanes ? lanes.photos : undefined;
      if (!lane) {
        return this.emptyLaneView(key);
      }
      const paused: boolean = lane.paused === true;
      const running: boolean = lane.running === true;
      let detail: string = running
        ? (paused ? '本轮结束后暂停' : '正在处理本轮演员写真')
        : (paused ? '自动任务已暂停，手工不受影响' : (scheduled ? '当前空闲' : '自动调度关闭，手工仍可用'));
      if (lane.done !== undefined && lane.total !== undefined && lane.total > 0) {
        detail = `${detail} · 本轮进度 ${lane.done}/${lane.total}`;
      } else if (lane.done !== undefined && lane.done > 0) {
        detail = `${detail} · 本轮已处理 ${lane.done} 项`;
      }
      const upd: string = this.formatUnixTime(lane.updated);
      return {
        key: key,
        title: '演员写真',
        badge: this.laneBadge(paused, running, scheduled, '运行中', '自动空闲'),
        detail: detail,
        sub: upd.length > 0 ? `最近更新：${upd}` : '',
        hasFailed: lane.failed === true,
        canToggle: true,
        paused: paused
      };
    }

    if (key === 'creators') {
      const lane: CreatorLane | undefined = lanes ? lanes.creators : undefined;
      if (!lane) {
        return this.emptyLaneView(key);
      }
      const paused: boolean = lane.paused === true;
      const pending: number = lane.pending !== undefined && lane.pending > 0 ? lane.pending : 0;
      const detail: string = pending > 0
        ? `正在为 ${pending} 位创作者补图`
        : (paused ? '自动补图已暂停' : '当前没有补图任务');
      return {
        key: key,
        title: '创作者图片',
        badge: this.laneBadge(paused, pending > 0, true, '处理中', '当前空闲'),
        detail: detail,
        sub: '图片部分来自已启用的站点',
        hasFailed: false,
        canToggle: true,
        paused: paused
      };
    }

    const vLane: VisionLane | undefined = lanes ? lanes.vision : undefined;
    if (!vLane) {
      return this.emptyLaneView('vision');
    }
    const vPaused: boolean = vLane.paused === true;
    const vRunning: boolean = vLane.running === true;
    const vAuto: boolean = vLane.automatic === true;
    let vBadge: BadgeStyle = { text: '当前空闲', color: Theme.TEXT_DIM, bg: this.cardHiBg() };
    if (vPaused && vRunning && vAuto) {
      vBadge = { text: '本轮后暂停', color: Theme.GOLD, bg: Theme.alphaOf(Theme.GOLD, 0.16) };
    } else if (vRunning) {
      vBadge = { text: vAuto ? '自动处理中' : '手动处理中', color: this.accentInk(), bg: this.accentSoftBg() };
    } else if (vPaused) {
      vBadge = { text: '已暂停', color: Theme.TEXT_DIM, bg: this.cardHiBg() };
    }
    let vDetail: string = vRunning ? '正在处理本轮剧照' : '当前空闲';
    if (vLane.done !== undefined && vLane.total !== undefined && vLane.total > 0) {
      vDetail = `${vDetail} · 本轮进度 ${vLane.done}/${vLane.total}`;
    } else if (vLane.done !== undefined && vLane.done > 0) {
      vDetail = `${vDetail} · 本轮已处理 ${vLane.done} 项`;
    }
    vDetail = `${vDetail} · ${vPaused ? '闲时自动处理已关闭' : '闲时自动处理已开启'}`;
    return {
      key: 'vision',
      title: '剧照找图',
      badge: vBadge,
      detail: vDetail,
      sub: '可在「视觉引擎」中调整闲时自动预热',
      hasFailed: false,
      canToggle: false,
      paused: vPaused
    };
  }

  private allJobs(): PortraitJob[] {
    if (!this.data || !this.data.jobs || !Array.isArray(this.data.jobs)) {
      return [];
    }
    return this.data.jobs;
  }

  private visibleJobs(): PortraitJob[] {
    const list: PortraitJob[] = this.allJobs();
    return this.showAllJobs || list.length <= DEFAULT_JOB_LIMIT ? list : list.slice(0, DEFAULT_JOB_LIMIT);
  }

  private noticeInRow(): boolean {
    return this.jobNoticeActor > 0 &&
      this.visibleJobs().some((job: PortraitJob) => job.actor_id === this.jobNoticeActor);
  }

  private jobDisplayName(job: PortraitJob): string {
    if (job.name && job.name.trim().length > 0) {
      return job.name.trim();
    }
    return job.actor_id !== undefined && job.actor_id > 0 ? `演员 #${job.actor_id}` : '未命名演员';
  }

  private jobStateLabel(state: string | undefined): string {
    if (state === 'running') {
      return '制作中';
    }
    if (state === 'pending') {
      return '排队中';
    }
    if (state === 'paused') {
      return '已暂停';
    }
    if (state === 'ready') {
      return '已完成';
    }
    if (state === 'full') {
      return '队列已满';
    }
    if (state === 'stopped') {
      return '已停止';
    }
    if (state === 'changed') {
      return '素材变动';
    }
    if (state === 'miss') {
      return '未找到合适画面';
    }
    if (state === 'error') {
      return '失败';
    }
    if (state === 'idle') {
      return '空闲';
    }
    return '未知';
  }

  private canRetryJob(job: PortraitJob): boolean {
    return this.isAdminNow && job.actor_id !== undefined && Number.isInteger(job.actor_id) &&
      job.actor_id > 0 && job.state === 'miss';
  }

  private jobStateBadge(state: string | undefined): BadgeStyle {
    const text: string = this.jobStateLabel(state);
    if (state === 'running' || state === 'ready') {
      return { text: text, color: this.accentInk(), bg: this.accentSoftBg() };
    }
    if (state === 'pending' || state === 'paused' || state === 'changed' || state === 'full') {
      return { text: text, color: Theme.GOLD, bg: Theme.alphaOf(Theme.GOLD, 0.16) };
    }
    if (state === 'error') {
      return { text: text, color: Theme.DANGER, bg: Theme.alphaOf(Theme.DANGER, 0.16) };
    }
    return { text: text, color: Theme.TEXT_DIM, bg: this.cardHiBg() };
  }

  private jobMessageText(job: PortraitJob): string {
    if (job.message && job.message.trim().length > 0) {
      return job.message.trim();
    }
    if (job.checked !== undefined && job.frames !== undefined) {
      return `已检查 ${job.checked} · 采样 ${job.frames} 帧`;
    }
    if (job.checked !== undefined) {
      return `已检查 ${job.checked}`;
    }
    return '暂无补充说明';
  }

  private jobStableId(job: PortraitJob, idx: number): string {
    const aid: number = job.actor_id !== undefined ? job.actor_id : -1;
    return `${idx}_${aid}`;
  }

  private jobRowKey(job: PortraitJob, idx: number): string {
    const aid: number = job.actor_id !== undefined ? job.actor_id : -1;
    const st: string = job.state ? job.state : '';
    const upd: number = job.updated !== undefined ? job.updated : 0;
    const content: string = this.jobMessageText(job);
    const error: string = this.jobNoticeActor === aid ? this.errorText : '';
    const exp: string = this.expandedReasonId === this.jobStableId(job, idx) ? 'e' : 'c';
    const act: string = this.actingKey.length > 0 ? this.actingKey : (this.loading ? 'l' : 'i');
    return `${idx}_${aid}_${st}_${upd}_${content}_${error}_${exp}_${act}_${this.themeEpoch}`;
  }

  private isActingJob(job: PortraitJob, action: string): boolean {
    if (job.actor_id === undefined) {
      return false;
    }
    return this.actingKey === `job:${job.actor_id}:${action}`;
  }

  private canPauseJob(job: PortraitJob): boolean {
    return job.actor_id !== undefined && job.actor_id > 0 && (job.state === 'running' || job.state === 'pending');
  }

  private canResumeJob(job: PortraitJob): boolean {
    return job.actor_id !== undefined && job.actor_id > 0 && job.state === 'paused';
  }

  private canStopJob(job: PortraitJob): boolean {
    return job.actor_id !== undefined && job.actor_id > 0 &&
      (job.state === 'running' || job.state === 'pending' || job.state === 'paused');
  }

  private isReasonExpanded(job: PortraitJob, idx: number): boolean {
    return this.expandedReasonId === this.jobStableId(job, idx);
  }

  private toggleReason(job: PortraitJob, idx: number): void {
    const id: string = this.jobStableId(job, idx);
    this.expandedReasonId = this.expandedReasonId === id ? '' : id;
  }

  @Builder
  renderLaneRow(item: LaneView) {
    Column({ space: Theme.G_XS }) {
      Row({ space: Theme.G_S }) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          Text(item.title)
            .fontSize(Theme.T_BODY)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .margin({ right: Theme.G_XS, bottom: 2 })

          Text(item.badge.text)
            .fontSize(Theme.T_META)
            .fontColor(item.badge.color)
            .backgroundColor(item.badge.bg)
            .padding({ left: 7, right: 7, top: 2, bottom: 2 })
            .borderRadius(Theme.R_PILL)
            .margin({ bottom: 2 })
        }
        .layoutWeight(1)

        if (item.canToggle) {
          Text(this.actingKey === `lane:${item.key}` ? '处理中' : (item.paused ? '恢复' : '暂停'))
            .fontSize(Theme.T_META)
            .fontWeight(FontWeight.Medium)
            .fontColor(item.paused ? this.accentInk() : Theme.TEXT)
            .backgroundColor(item.paused ? this.accentSoftBg() : this.cardHiBg())
            .border({ width: 1, color: item.paused ? Theme.accentAlpha(0.35) : Theme.STROKE_HI })
            .borderRadius(Theme.R_PILL)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .opacity(this.isBusy() ? 0.5 : 1)
            .onClick(() => {
              this.onToggleLane(item.key, item.paused);
            })
        }
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      Text(item.detail)
        .fontSize(Theme.T_META)
        .fontColor(Theme.TEXT_DIM)
        .width('100%')

      if (item.hasFailed) {
        Text('本轮有失败，可稍后重试')
          .fontSize(Theme.T_META)
          .fontColor(Theme.DANGER)
          .width('100%')
      }

      if (item.sub.length > 0) {
        Text(item.sub)
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }
    }
    .width('100%')
    .padding(Theme.G_S)
    .backgroundColor(this.raisedBg())
    .borderRadius(Theme.RADIUS)
    .border({ width: 1, color: Theme.STROKE })
  }

  @Builder
  renderJobCard(job: PortraitJob, idx: number, badge: BadgeStyle) {
    Column({ space: Theme.G_XS }) {
      Row({ space: Theme.G_XS }) {
        Text(this.jobDisplayName(job))
          .fontSize(Theme.T_BODY)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)

        if (job.auto !== undefined) {
          Text(job.auto ? '自动' : '手动')
            .fontSize(Theme.T_META)
            .fontColor(Theme.TEXT_DIM)
            .backgroundColor(this.cardHiBg())
            .padding({ left: 6, right: 6, top: 2, bottom: 2 })
            .borderRadius(Theme.R_PILL)
        }

        Text(badge.text)
          .fontSize(Theme.T_META)
          .fontColor(badge.color)
          .backgroundColor(badge.bg)
          .padding({ left: 7, right: 7, top: 2, bottom: 2 })
          .borderRadius(Theme.R_PILL)
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      Text(this.jobMessageText(job))
        .fontSize(Theme.T_META)
        .fontColor(Theme.TEXT_DIM)
        .width('100%')
        .maxLines(this.isReasonExpanded(job, idx) ? 30 : 3)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .onClick(() => {
          if (this.jobMessageText(job).length > 48) {
            this.toggleReason(job, idx);
          }
        })

      if (this.jobMessageText(job).length > 48) {
        Text(this.isReasonExpanded(job, idx) ? '收起说明' : '展开完整说明')
          .fontSize(Theme.T_META)
          .fontColor(this.accentInk())
          .onClick(() => {
            this.toggleReason(job, idx);
          })
      }

      if (this.formatUnixTime(job.updated).length > 0) {
        Text(`更新于 ${this.formatUnixTime(job.updated)}`)
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }

      if (this.jobNoticeActor === job.actor_id && this.errorText.length > 0) {
        Text(this.errorText)
          .fontSize(Theme.T_META)
          .fontColor(Theme.DANGER)
          .width('100%')
      }

      if (job.auto === true && job.state === 'paused') {
        Text('点继续将转为本次手动执行')
          .fontSize(Theme.T_META)
          .fontColor(Theme.GOLD)
          .width('100%')
      }

      if (this.canPauseJob(job) || this.canResumeJob(job) || this.canStopJob(job) || this.canRetryJob(job)) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          if (this.canPauseJob(job)) {
            Text(this.isActingJob(job, 'pause') ? '暂停中' : '暂停')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT)
              .backgroundColor(this.cardHiBg())
              .border({ width: 1, color: Theme.STROKE_HI })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ right: Theme.G_XS, top: 2 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                this.onJobAction(job, 'pause');
              })
          }

          if (this.canPauseJob(job)) {
            Text('刷新进度')
              .fontSize(Theme.T_META)
              .fontColor(this.accentInk())
              .backgroundColor(this.accentSoftBg())
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ top: 2, right: Theme.G_XS })
              .opacity(this.isBusy() ? 0.5 : 1)
              .enabled(!this.isBusy())
              .onClick(() => {
                this.onRefreshTap();
              })
          }

          if (this.canRetryJob(job)) {
            Text(this.isActingJob(job, 'retry') ? '查找中' : '再找一批')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT)
              .backgroundColor(this.cardHiBg())
              .border({ width: 1, color: Theme.STROKE_HI })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ right: Theme.G_XS, top: 2 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .enabled(!this.isBusy())
              .onClick(() => {
                this.onJobAction(job, 'retry');
              })
          }

          if (this.canResumeJob(job)) {
            Text(this.isActingJob(job, 'resume') ? '继续中' : (job.auto === true ? '手动继续' : '继续'))
              .fontSize(Theme.T_META)
              .fontColor(this.accentInk())
              .backgroundColor(this.accentSoftBg())
              .border({ width: 1, color: Theme.accentAlpha(0.35) })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ right: Theme.G_XS, top: 2 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                this.onJobAction(job, 'resume');
              })
          }

          if (this.canStopJob(job)) {
            Text(this.isActingJob(job, 'stop') ? '停止中' : '停止')
              .fontSize(Theme.T_META)
              .fontColor(Theme.DANGER)
              .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
              .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.35) })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ top: 2 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                this.onJobAction(job, 'stop');
              })
          }
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding(Theme.G_S)
    .backgroundColor(this.raisedBg())
    .borderRadius(Theme.RADIUS)
    .border({ width: 1, color: Theme.STROKE })
  }

  build() {
    Column() {
      if (this.isAdminNow) {
        Column({ space: Theme.G_S }) {
          Row({ space: Theme.G_S }) {
            Column({ space: 2 }) {
              Row({ space: Theme.G_XS }) {
                Text('预热管理')
                  .fontSize(Theme.T_BODY)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                  .maxLines(1)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })

                Text('管理员')
                  .fontSize(Theme.T_META)
                  .fontColor(this.accentInk())
                  .backgroundColor(this.accentSoftBg())
                  .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                  .borderRadius(Theme.R_PILL)
              }
              .alignItems(VerticalAlign.Center)

              Text('管理封面、肖像、写真和剧照找图')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_DIM)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
            }
            .alignItems(HorizontalAlign.Start)
            .layoutWeight(1)

            Text(this.expanded ? '收起 ▲' : '展开 ▼')
              .fontSize(Theme.T_META)
              .fontColor(this.accentInk())
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)
          .onClick(() => {
            this.onToggleExpand();
          })

          if (this.expanded) {
            Divider().color(Theme.STROKE).strokeWidth(1)

            Row({ space: Theme.G_S }) {
              Column({ space: 2 }) {
                if (this.data !== null) {
                  Text(this.data.scheduled === false ? '自动调度已关闭，手动制作仍可用' : '自动调度已开启')
                    .fontSize(Theme.T_META)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(this.data.scheduled === false ? Theme.GOLD : this.accentInk())
                } else {
                  Text(this.loading ? '正在读取预热状态...' : '尚未获取预热状态')
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.TEXT_DIM)
                }

                if (this.lastLoadedAt > 0) {
                  Text(`最近刷新：${this.formatUnixTime(this.lastLoadedAt)}`)
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.TEXT_FAINT)
                }
              }
              .alignItems(HorizontalAlign.Start)
              .layoutWeight(1)

              Text(this.loading ? '刷新中...' : '刷新')
                .fontSize(Theme.T_META)
                .fontWeight(FontWeight.Medium)
                .fontColor(this.accentInk())
                .backgroundColor(this.accentSoftBg())
                .border({ width: 1, color: Theme.accentAlpha(0.35) })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                .opacity(this.isBusy() ? 0.5 : 1)
                .onClick(() => {
                  this.onRefreshTap();
                })
            }
            .width('100%')
            .alignItems(VerticalAlign.Center)

            if (this.errorText.length > 0 && !this.noticeInRow()) {
              Text(this.errorText)
                .fontSize(Theme.T_META)
                .fontColor(Theme.DANGER)
                .width('100%')
                .padding(Theme.G_S)
                .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
                .borderRadius(Theme.RADIUS)
                .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.35) })
            }

            if (this.noticeText.length > 0 && !this.noticeInRow()) {
              Text(this.noticeText)
                .fontSize(Theme.T_META)
                .fontColor(this.accentInk())
                .width('100%')
                .padding(Theme.G_S)
                .backgroundColor(this.accentSoftBg())
                .borderRadius(Theme.RADIUS)
                .border({ width: 1, color: Theme.accentAlpha(0.32) })
            }

            if (this.data === null) {
              Text(this.loading ? '正在连接服务端查询...' : '暂无可显示数据，可点击右上角刷新重试')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_FAINT)
                .width('100%')
                .padding({ top: Theme.G_S, bottom: Theme.G_S })
            } else {
              Text('暂停只影响自动处理，手动制作不受影响。')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_FAINT)
                .width('100%')

              Column({ space: Theme.G_XS }) {
                this.renderLaneRow(this.laneView('covers'))
                this.renderLaneRow(this.laneView('portraits'))
                this.renderLaneRow(this.laneView('photos'))
                this.renderLaneRow(this.laneView('creators'))
                this.renderLaneRow(this.laneView('vision'))
              }
              .width('100%')

              Row({ space: Theme.G_S }) {
                Text('动态肖像制作记录')
                  .fontSize(Theme.T_META)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT_DIM)
                  .layoutWeight(1)

                if (this.allJobs().length > 0) {
                  Text(`最近 ${this.allJobs().length} 条`)
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.TEXT_FAINT)
                }
              }
              .width('100%')
              .padding({ top: Theme.G_XS })

              if (this.allJobs().length === 0) {
                Text('近期暂无动态肖像制作记录')
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_FAINT)
                  .width('100%')
                  .padding(Theme.G_S)
                  .backgroundColor(this.raisedBg())
                  .borderRadius(Theme.RADIUS)
                  .border({ width: 1, color: Theme.STROKE })
              } else {
                Column({ space: Theme.G_XS }) {
                  ForEach(
                    this.visibleJobs(),
                    (job: PortraitJob, idx: number) => {
                      this.renderJobCard(job, idx, this.jobStateBadge(job.state))
                    },
                    (job: PortraitJob, idx: number) => this.jobRowKey(job, idx)
                  )
                }
                .width('100%')

                if (this.allJobs().length > DEFAULT_JOB_LIMIT) {
                  Text(this.showAllJobs ? '收起更多记录' : `展开其余 ${this.allJobs().length - DEFAULT_JOB_LIMIT} 条记录`)
                    .fontSize(Theme.T_META)
                    .fontColor(this.accentInk())
                    .width('100%')
                    .textAlign(TextAlign.Center)
                    .padding({ top: Theme.G_XS, bottom: Theme.G_XS })
                    .onClick(() => {
                      this.showAllJobs = !this.showAllJobs;
                    })
                }
              }
            }
          }
        }
        .width('100%')
        .padding(Theme.G_M)
        .backgroundColor(this.cardBg())
        .borderRadius(Theme.R_CARD)
        .border({ width: 1, color: Theme.STROKE })
      }
    }
    .width('100%')
    .onVisibleAreaChange([0.0, 1.0], (isVisible: boolean, ratio: number) => {
      if (isVisible && ratio >= 0) {
        this.syncIdentity();
      }
    })
  }
}
