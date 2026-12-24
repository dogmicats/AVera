import { curves, promptAction, router } from '@kit.ArkUI';
import { pasteboard } from '@kit.BasicServicesKit';
import {
  ApiClient, DownloadChoices, DownloadSelectionResult, DownloadServiceOption,
  PoolAutoPushFilters, PoolBatchDecideResult, PoolChannelInfo, PoolChannelsResult,
  PoolItem, PoolLinkCandidate, PoolTombstone, PoolTool, PoolTarget
} from '../common/ApiClient';
import { Haptics } from '../common/Haptics';
import { setPageFullScreen } from '../common/PageFullscreen';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { GlassBack, GlassCapsule, PageTitle } from '../view/GlassKit';
import { DownloadCenter } from '../view/DownloadCenter';
import { SettingsAmbientGlow } from '../view/SettingsKit';

interface PoolChannelPatchBody {
  enabled: boolean;
  dispatch_mode: string;
  poll_interval_minutes: number;
  auto_push_filters: PoolAutoPushFilters;
}

interface ChannelTab {
  key: string;
  label: string;
}

interface HandoffDest {
  key: string;
  label: string;
  active: boolean;
  kind: string;
  provider: string;
  useRoute: boolean;
  missingService: boolean;
  tool?: PoolTool;
}

const POOL_CHANNELS: ChannelTab[] = [
  { key: '', label: '全部来源' },
  { key: 'actor_radar', label: '演员雷达' },
  { key: 'userscript_import', label: '油猴导入' },
  { key: 'rss_forum', label: '论坛 RSS' },
  { key: 'quality_upgrade', label: '洗版候选' },
  { key: 'manual_mcp', label: '手动 / MCP' }
];

/**
 * 分来源订阅池（库存物理分离 + 实时联动）+ 极速滑卡审片 + 磁力/ED2K 一键复制。
 */
@Entry
@Component
struct SubscriptionPoolPage {
  @State showDownloads: boolean = false;
  @State viewMode: string = 'cards'; // cards | swipe | tombstones
  @State channel: string = '';
  @State channels: PoolChannelInfo[] = [];
  @State poolOffset: number = 0;
  @State total: number = 0;
  @State entry: string = '';
  @State query: string = '';
  @State tools: PoolTool[] = [];
  @State choices: DownloadChoices | null = null;
  @State targetId: number = -1;
  @State deliveryId: number = -1;
  @State localOnly: boolean = false;
  @State needSub: boolean = false;
  @State quality: number = 0;
  @State uri: string = '';
  @State uriLabel: string = '';
  private requestNo: number = 0;
  private choicesSeq: number = 0;
  private choicesRequested: boolean = false;
  private boundSession: AccountSession | null = null;
  private alive: boolean = true;
  @State items: PoolItem[] = [];
  @State tombstones: PoolTombstone[] = [];
  @State counts: Record<string, number> = {};
  @State loading: boolean = true;
  @State errMsg: string = '';
  @State swipeIdx: number = 0;
  @State dragX: number = 0;
  @State busyId: number = -1;
  // 分池策略编辑面板
  @State configOpen: boolean = false;
  @State savingConfig: boolean = false;
  @State editEnabled: boolean = true;
  @State editMode: string = 'manual_review';
  @State editPollMin: number = 360;
  @State editSkipComp: boolean = true;
  @State editReqLinks: boolean = false;
  @State editMaxPerRun: number = 10;
  @State editBlockedText: string = '';
  // 批量挑选多选模式
  @State batchMode: boolean = false;
  @State selectedIds: number[] = [];
  @State batchBusy: boolean = false;
  @StorageProp('amaneTopInset') topInset: number = 30;
  private navStack: NavPathStack = new NavPathStack();

  aboutToAppear(): void {
    this.alive = true;
    this.resetSession();
    void this.load();
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.requestNo += 1;
    this.choicesSeq += 1;
  }

  onBackPress(): boolean {
    if (!this.showDownloads) return false;
    this.showDownloads = false;
    return true;
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
    if (this.boundSession !== null && !Store.I.isSessionCurrent(this.boundSession)) {
      this.resetSession();
      void this.load();
    }
  }

  private resetSession(): void {
    this.boundSession = Store.I.captureSession();
    this.requestNo += 1;
    this.choicesSeq += 1;
    this.choicesRequested = false;
    this.choices = null;
    this.tools = [];
    this.items = [];
    this.tombstones = [];
    this.deliveryId = -1;
    this.targetId = -1;
    this.uri = '';
    this.uriLabel = '';
    this.busyId = -1;
  }

  private ensureSession(): AccountSession {
    if (this.boundSession === null || !Store.I.isSessionCurrent(this.boundSession)) {
      this.resetSession();
    }
    return this.boundSession as AccountSession;
  }

  private async loadChoicesOnce(): Promise<void> {
    const bound: AccountSession = this.ensureSession();
    if (this.choicesRequested) {
      return;
    }
    this.choicesRequested = true;
    const seq: number = ++this.choicesSeq;
    try {
      const res: DownloadChoices = await ApiClient.downloadChoices();
      if (!this.alive || seq !== this.choicesSeq || !Store.I.isSessionCurrent(bound)) {
        return;
      }
      this.choices = res;
    } catch (_e) {
      if (!this.alive || seq !== this.choicesSeq || !Store.I.isSessionCurrent(bound)) {
        return;
      }
      this.choices = null;
    }
  }

  private toast(msg: string): void {
    try {
      promptAction.showToast({ message: msg, duration: 2000 });
    } catch (_ignored) {
      // ignore
    }
  }

  private async load(): Promise<void> {
    const bound: AccountSession = this.ensureSession();
    if (!this.choicesRequested) {
      void this.loadChoicesOnce();
    }
    const req = ++this.requestNo;
    this.deliveryId = -1;
    this.targetId = -1;
    this.uri = '';
    this.uriLabel = '';
    this.loading = true;
    this.errMsg = '';
    try {
      // 同步拉取全部分池清单与各自策略
      try {
        const chRes: PoolChannelsResult = await ApiClient.listPoolChannels();
        if (!this.alive || req !== this.requestNo || !Store.I.isSessionCurrent(bound)) return;
        this.channels = chRes.channels;
        this.syncChannelEditor();
      } catch (_ignored) {
        // 兼容老服务端无 /api/v1/pool/channels
      }
      if (!this.alive || req !== this.requestNo || !Store.I.isSessionCurrent(bound)) return;
      if (this.viewMode === 'tombstones') {
        const tombstones = await ApiClient.listPoolTombstones();
        if (!this.alive || req !== this.requestNo || !Store.I.isSessionCurrent(bound)) return;
        this.tombstones = tombstones;
      } else {
        const res = await ApiClient.listPoolItems(this.channel, '', 36, this.poolOffset, this.query);
        if (!this.alive || req !== this.requestNo || !Store.I.isSessionCurrent(bound)) return;
        if (!res.items.length && this.poolOffset > 0) {
          this.changePage(Math.max(0, Math.ceil(res.total / 36) - 1) * 36);
          return;
        }
        this.total = res.total;
        let tools: PoolTool[] = [];
        try { tools = await ApiClient.listReceivingTools(); } catch (_e) {}
        if (!this.alive || req !== this.requestNo || !Store.I.isSessionCurrent(bound)) return;
        this.tools = tools;
        this.items = res.items;
        this.counts = res.counts_by_state;
        this.selectedIds = [];
        if (this.swipeIdx >= this.swipeDeck().length) {
          this.swipeIdx = 0;
        }
      }
    } catch (_err) {
      if (!this.alive || req !== this.requestNo || !Store.I.isSessionCurrent(bound)) return;
      this.errMsg = '加载订阅池失败，请检查服务器连接与登录状态';
    }
    if (this.alive && req === this.requestNo && Store.I.isSessionCurrent(bound)) {
      this.loading = false;
    }
  }

  private changePage(next: number): void {
    this.poolOffset = next;
    this.swipeIdx = 0;
    this.selectedIds = [];
    this.load();
  }

  private setSearch(): void {
    this.query = this.entry.trim();
    this.changePage(0);
  }

  private targetLabel(item: PoolItem): string {
    const t = item.wait_target;
    if (!t) return '等特定版本';
    const parts: string[] = [];
    if (t.require_local) parts.push('本地');
    if (t.min_resolution > 0) parts.push(t.min_resolution === 2160 ? '4K' : `${t.min_resolution}p 以上`);
    if (t.subtitled) parts.push('中字');
    return (item.target_met ? '已找到 · ' : '等 ') + parts.join(' · ');
  }

  private editTarget(item: PoolItem): void {
    this.deliveryId = -1;
    this.uri = '';
    this.uriLabel = '';
    this.targetId = this.targetId === item.id ? -1 : item.id;
    this.localOnly = item.wait_target?.require_local ?? false;
    this.quality = item.wait_target?.min_resolution ?? 0;
    this.needSub = item.wait_target?.subtitled ?? false;
  }

  private async saveTarget(item: PoolItem, clear: boolean): Promise<void> {
    if (this.busyId !== -1) return;
    const spec: PoolTarget = { min_resolution: this.quality, subtitled: this.needSub, require_local: this.localOnly };
    this.busyId = item.id;
    try {
      const met = await ApiClient.setPoolTarget(item.id, clear ? null : spec);
      this.toast(met ? '已找到符合条件的文件' : clear ? '继续等任意版本' : '已加入想看，等符合条件的文件入库');
      await this.load();
    } catch (_e) {
      this.toast('没有保存等待条件，请刷新后再试');
    } finally {
      this.busyId = -1;
    }
  }

  private isSendableUri(uri: string): boolean {
    const low: string = uri.toLowerCase();
    return low.startsWith('magnet:?') || low.startsWith('ed2k://|file|');
  }

  private sendableCandidates(item: PoolItem): PoolLinkCandidate[] {
    const out: PoolLinkCandidate[] = [];
    if (item.links !== undefined) {
      for (let i = 0; i < item.links.length; i++) {
        if (this.isSendableUri(item.links[i].uri)) {
          out.push(item.links[i]);
        }
      }
      return out;
    }
    const raw: string[] = item.payload.links !== undefined ? item.payload.links : [];
    for (let i = 0; i < raw.length; i++) {
      if (this.isSendableUri(raw[i])) {
        out.push({ uri: raw[i], label: '', size_text: '' });
      }
    }
    return out;
  }

  private sanitizeLabel(raw: string): string {
    const trimmed: string = raw.trim();
    if (trimmed.length === 0) return '';
    if (/(?:https?|ed2k|magnet):/i.test(trimmed)) return '';
    return trimmed.slice(0, 160);
  }

  private sourceName(uri: string, label: string = ''): string {
    const cleanLabel: string = this.sanitizeLabel(label);
    if (cleanLabel.length > 0) return cleanLabel;
    const ed: boolean = uri.toLowerCase().startsWith('ed2k:');
    try {
      const name: string = ed ? (uri.split('|')[2] || '') : ((uri.split('dn=')[1] || '').split('&')[0] || '');
      if (name.length > 0) {
        const decoded: string = decodeURIComponent(name.replace(/\+/g, ' '));
        const clean: string = this.sanitizeLabel(decoded);
        if (clean.length > 0) return clean;
      }
    } catch (_e) {}
    return ed ? 'ED2K' : '磁力链接';
  }

  private candidateText(cand: PoolLinkCandidate): string {
    const base: string = this.sourceName(cand.uri, cand.label);
    const size: string = this.sanitizeLabel(cand.size_text);
    return size.length > 0 ? `${base} · ${size}` : base;
  }

  private preferredRoute(uri: string): string {
    const ch: DownloadChoices | null = this.choices;
    if (uri.length === 0 || ch === null) return '';
    return uri.toLowerCase().startsWith('ed2k:') ? ch.routes.ed2k : ch.routes.magnet;
  }

  private findService(id: string): DownloadServiceOption | undefined {
    const ch: DownloadChoices | null = this.choices;
    if (id.length === 0 || ch === null) return undefined;
    for (let i = 0; i < ch.services.length; i++) {
      if (ch.services[i].id === id) {
        return ch.services[i];
      }
    }
    return undefined;
  }

  private canHandoff(item: PoolItem): boolean {
    const ch: DownloadChoices | null = this.choices;
    if (item.state === 'fulfilled' || item.state === 'deferred') return false;
    if (item.delivery !== undefined && item.delivery.state !== 'failed') return false;
    const links: PoolLinkCandidate[] = this.sendableCandidates(item);
    if (links.length === 0) return false;
    if (this.tools.length > 0) return true;
    if (ch !== null) {
      if (ch.services.length > 0) return true;
      for (let i = 0; i < links.length; i++) {
        if (this.preferredRoute(links[i].uri).length > 0) return true;
      }
    }
    return false;
  }

  private destOptions(uri: string): HandoffDest[] {
    const out: HandoffDest[] = [];
    if (uri.length === 0) return out;
    const ch: DownloadChoices | null = this.choices;
    const route: string = this.preferredRoute(uri);
    if (route.length > 0) {
      const assigned: DownloadServiceOption | undefined = this.findService(route);
      const missing: boolean = assigned === undefined;
      out.push({
        key: `route:${route}`,
        label: assigned !== undefined ? `我的默认 · ${assigned.name}` : `我的默认 · ${route}（等服务恢复）`,
        active: true,
        kind: 'route',
        provider: route,
        useRoute: true,
        missingService: missing
      });
    }
    if (ch !== null) {
      for (let i = 0; i < ch.services.length; i++) {
        const svc: DownloadServiceOption = ch.services[i];
        if (svc.id === route) continue;
        out.push({
          key: `service:${svc.id}`,
          label: `下载中心 · ${svc.name}`,
          active: false,
          kind: 'service',
          provider: svc.id,
          useRoute: false,
          missingService: false
        });
      }
    }
    for (let i = 0; i < this.tools.length; i++) {
      const tool: PoolTool = this.tools[i];
      out.push({
        key: `tool:${tool.plugin_id}:${tool.id}`,
        label: tool.label,
        active: false,
        kind: 'tool',
        provider: '',
        useRoute: false,
        missingService: false,
        tool
      });
    }
    return out;
  }

  private hasDownloadCenterDest(uri: string): boolean {
    if (uri.length === 0 || this.choices === null) return false;
    return this.preferredRoute(uri).length > 0 || this.choices.services.length > 0;
  }

  private async sendSelection(item: PoolItem, dest: HandoffDest): Promise<void> {
    if (this.busyId !== -1 || this.uri.length === 0 || dest.provider.length === 0) return;
    if (this.boundSession === null || !Store.I.isSessionCurrent(this.boundSession)) {
      this.resetSession();
      void this.load();
      return;
    }
    const bound: AccountSession = this.boundSession;
    const selected: string = this.uri;
    const selectedName: string = this.sourceName(selected, this.uriLabel);
    const dispatchEnabled: boolean = this.choices !== null ? this.choices.dispatch_enabled : false;
    const missingNote: string = dest.missingService ? '当前服务暂不可用，将保留默认偏好等待恢复。' : '';
    const modeNote: string = dispatchEnabled
      ? '同时加入想看，确认后留出一分钟撤回，准备好后只交给所选服务。'
      : '同时加入想看。自动派发已关闭，确认后仅排队，不会自动发送。';
    try {
      const confirm = await promptAction.showDialog({
        title: dispatchEnabled ? '加入下载中心' : '加入下载中心（仅排队）',
        message: `${selectedName}。目标：${dest.label}。${missingNote}${modeNote}`,
        buttons: [
          { text: '取消', color: Theme.TEXT_DIM },
          { text: dispatchEnabled ? '确认加入下载中心' : '确认仅排队', color: Theme.ACCENT }
        ]
      });
      if (!this.alive) return;
      if (!Store.I.isSessionCurrent(bound)) {
        this.resetSession();
        void this.load();
        return;
      }
      if (confirm.index !== 1 || this.busyId !== -1) return;
    } catch (_e) {
      return;
    }
    this.busyId = item.id;
    let stale: boolean = false;
    try {
      const res: DownloadSelectionResult = await ApiClient.selectDownload(
        item.id, selected, dest.provider, dest.useRoute
      );
      if (!this.alive) return;
      if (!Store.I.isSessionCurrent(bound)) {
        stale = true;
        return;
      }
      if (!res.created) {
        this.toast('下载中心已有记录，保留原选择和排位。');
      } else if (res.task.state === 'needs_review') {
        this.toast('发现原交付记录，已留待核实，不会重发。');
      } else if (!dispatchEnabled) {
        this.toast('已加入下载中心（仅排队），可在下载中心查看或撤回。');
      } else {
        this.toast('已加入下载中心，可在下载中心查看或撤回。');
      }
    } catch (_e) {
      if (!this.alive) return;
      if (!Store.I.isSessionCurrent(bound)) {
        stale = true;
        return;
      }
      this.toast('未确认加入结果，请先在下载中心核对原任务。');
    } finally {
      if (this.alive) {
        if (stale || !Store.I.isSessionCurrent(bound)) {
          this.resetSession();
          void this.load();
        } else {
          this.deliveryId = -1;
          this.uri = '';
          this.uriLabel = '';
          try {
            await this.load();
          } finally {
            if (this.alive && Store.I.isSessionCurrent(bound)) {
              this.busyId = -1;
            }
          }
        }
      }
    }
  }

  private async sendPool(item: PoolItem, tool?: PoolTool): Promise<void> {
    if (this.busyId !== -1 || (tool && !this.uri)) return;
    if (this.boundSession === null || !Store.I.isSessionCurrent(this.boundSession)) {
      this.resetSession();
      void this.load();
      return;
    }
    const bound: AccountSession = this.boundSession;
    const selected: string = this.uri;
    const selectedName: string = this.sourceName(selected, this.uriLabel);
    try {
      const confirm = await promptAction.showDialog({
        title: tool ? tool.label : '重试交付',
        message: (tool ? selectedName : '重新发送上次选择的链接给原工具') +
          '。接收后仍会等待文件入库。',
        buttons: [{ text: '取消', color: Theme.TEXT_DIM }, { text: tool ? '确认交给工具' : '确认重试', color: Theme.ACCENT }]
      });
      if (!this.alive) return;
      if (!Store.I.isSessionCurrent(bound)) {
        this.resetSession();
        void this.load();
        return;
      }
      if (confirm.index !== 1 || this.busyId !== -1) return;
    } catch (_e) { return; }
    this.busyId = item.id;
    let stale: boolean = false;
    try {
      if (tool) {
        const result = await ApiClient.batchDecidePoolItems([item.id], 'want', 'harmony_handoff',
          tool.plugin_id + ':' + tool.id, selected);
        if (!this.alive) return;
        if (!Store.I.isSessionCurrent(bound)) {
          stale = true;
          return;
        }
        if (result.failed_ids.length) this.toast('未能提交，请刷新后重新选择');
      } else {
        await ApiClient.retryPoolDelivery(item.id);
        if (!this.alive) return;
        if (!Store.I.isSessionCurrent(bound)) {
          stale = true;
          return;
        }
      }
    } catch (_e) {
      if (!this.alive) return;
      if (!Store.I.isSessionCurrent(bound)) {
        stale = true;
        return;
      }
      this.toast('未收到回执，请先去工具核对，避免重复提交');
    } finally {
      if (this.alive) {
        if (stale || !Store.I.isSessionCurrent(bound)) {
          this.resetSession();
          void this.load();
        } else {
          this.deliveryId = -1;
          this.uri = '';
          this.uriLabel = '';
          try {
            await this.load();
          } finally {
            if (this.alive && Store.I.isSessionCurrent(bound)) {
              this.busyId = -1;
            }
          }
        }
      }
    }
  }

  @Builder
  PoolNavigation() {
    Row({ space: 8 }) {
      TextInput({ text: this.entry, placeholder: '搜番号或片名' }).layoutWeight(1).height(36).maxLength(96)
        .backgroundColor(Theme.CARD_HI).fontColor(Theme.TEXT).fontSize(13)
        .onChange((v: string) => { this.entry = v; })
        .onSubmit(() => { this.setSearch(); })
      GlassCapsule({ label: '搜索', active: this.query.length > 0, onTap: () => { this.setSearch(); } })
      if (this.query.length > 0) {
        GlassCapsule({ label: '清空', onTap: () => { this.entry = ''; this.setSearch(); } })
      }
    }.width('100%')
    if (this.total > 36 || this.poolOffset > 0) {
      Row({ space: 10 }) {
        if (this.poolOffset > 0) {
          GlassCapsule({ label: '上一页', onTap: () => { this.changePage(Math.max(0, this.poolOffset - 36)); } })
        }
        Text(`第 ${Math.floor(this.poolOffset / 36) + 1} 页 · 共 ${this.total} 部`)
          .layoutWeight(1).textAlign(TextAlign.Center).fontColor(Theme.TEXT_DIM).fontSize(12)
        if (this.poolOffset + 36 < this.total) {
          GlassCapsule({ label: '下一页', onTap: () => { this.changePage(this.poolOffset + 36); } })
        }
      }.width('100%')
    }
    if (this.currentChannelInfo()?.read_only) {
      Text('历史批量导入。没有足够记录确定来源，原始条目和选择均保留。')
        .fontColor(Theme.TEXT_DIM).fontSize(12)
    }
  }

  @Builder
  WaitingAndDelivery(item: PoolItem) {
    if (item.state !== 'fulfilled' && !this.batchMode) {
      Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
        GlassCapsule({ label: this.targetLabel(item), active: this.targetId === item.id || !!item.wait_target,
          onTap: () => { this.editTarget(item); } })
        if (this.canHandoff(item)) {
          GlassCapsule({ label: '交给下载工具', active: this.deliveryId === item.id,
            onTap: () => {
              this.targetId = -1;
              this.uri = '';
              this.uriLabel = '';
              this.deliveryId = this.deliveryId === item.id ? -1 : item.id;
            } })
        }
      }
      if (this.targetId === item.id) {
        Text('同一份文件需满足全部条件。仅限本地硬盘文件（不含网盘）。只加入想看，文件入库后自动核对，不会自动下载。')
          .fontSize(12).fontColor(Theme.TEXT_DIM)
        Flex({ wrap: FlexWrap.Wrap }) {
          GlassCapsule({ label: '只等本地', active: this.localOnly, onTap: () => { this.localOnly = !this.localOnly; } })
          GlassCapsule({ label: '中文字幕', active: this.needSub, onTap: () => { this.needSub = !this.needSub; } })
        }
        Flex({ wrap: FlexWrap.Wrap }) {
          ForEach([0, 720, 1080, 2160], (q: number) => {
            GlassCapsule({ label: q === 0 ? '不限' : q === 2160 ? '4K' : `${q}p+`, active: this.quality === q,
              onTap: () => { this.quality = q; } })
          }, (q: number) => String(q))
        }
        Row({ space: 6 }) {
          if (this.quality > 0 || this.localOnly || this.needSub) {
            GlassCapsule({ label: '加入想看并等待', active: true, onTap: () => { this.saveTarget(item, false); } })
          }
          if (item.wait_target) {
            GlassCapsule({ label: '改等任意版本', onTap: () => { this.saveTarget(item, true); } })
          }
        }
      }
      if (item.delivery) {
        Text(item.delivery.message).fontSize(12).fontColor(Theme.TEXT_DIM)
        if (item.delivery.can_retry) {
          GlassCapsule({ label: '重试交付', onTap: () => { this.sendPool(item); } })
        }
      }
      if (this.deliveryId === item.id && this.canHandoff(item)) {
        Text('先选择一条已验证链接，再选择下载方式。').fontSize(12).fontColor(Theme.TEXT_DIM)
        ForEach(this.sendableCandidates(item), (cand: PoolLinkCandidate, idx: number) => {
          Text(`${idx + 1}. ${this.candidateText(cand)}`).fontSize(13).maxLines(3)
            .fontColor(this.uri === cand.uri ? Theme.ACCENT_INK : Theme.TEXT)
            .width('100%').padding(10).borderRadius(10)
            .backgroundColor(this.uri === cand.uri ? Theme.accentAlpha(0.2) : Theme.CARD_HI)
            .onClick(() => {
              this.uri = cand.uri;
              this.uriLabel = cand.label;
            })
        }, (cand: PoolLinkCandidate, idx: number) => `${item.id}-cand-${idx}-${this.uri === cand.uri ? 1 : 0}`)
        if (this.uri.length > 0) {
          if (this.hasDownloadCenterDest(this.uri)) {
            Text(this.choices !== null && !this.choices.dispatch_enabled
              ? '自动派发已关闭，选择下载中心或我的默认时仅排队，不会自动发送。'
              : '选择下载中心或我的默认会同时加入想看，确认后只交给所选服务。')
              .fontSize(12).fontColor(Theme.TEXT_DIM)
          }
          if (this.destOptions(this.uri).length === 0) {
            Text('当前协议暂无可用服务或已保存默认路由。').fontSize(12).fontColor(Theme.TEXT_DIM)
          } else {
            Flex({ wrap: FlexWrap.Wrap }) {
              ForEach(this.destOptions(this.uri), (dest: HandoffDest) => {
                Row() {
                  GlassCapsule({
                    label: dest.label,
                    active: dest.active,
                    onTap: () => {
                      if (dest.kind === 'tool' && dest.tool !== undefined) {
                        void this.sendPool(item, dest.tool);
                      } else {
                        void this.sendSelection(item, dest);
                      }
                    }
                  })
                }
                .opacity(this.busyId === item.id ? 0.45 : 1)
                .enabled(this.busyId !== item.id)
                .margin({ right: 6, bottom: 6 })
              }, (dest: HandoffDest) => `${item.id}-${dest.key}-${dest.label}-${dest.active ? 1 : 0}-${this.busyId === item.id ? 1 : 0}`)
            }
          }
        }
      }
    }
  }

  private currentChannelInfo(): PoolChannelInfo | undefined {
    if (this.channel.length === 0) {
      return undefined;
    }
    for (let i = 0; i < this.channels.length; i++) {
      if (this.channels[i].channel === this.channel) {
        return this.channels[i];
      }
    }
    return undefined;
  }

  private syncChannelEditor(): void {
    const info: PoolChannelInfo | undefined = this.currentChannelInfo();
    if (info === undefined) {
      return;
    }
    this.editEnabled = info.enabled;
    this.editMode = info.dispatch_mode;
    this.editPollMin = info.poll_interval_minutes;
    this.editSkipComp = info.auto_push_filters.skip_compilations;
    this.editReqLinks = info.auto_push_filters.require_links;
    this.editMaxPerRun = info.auto_push_filters.max_per_run;
    this.editBlockedText = info.auto_push_filters.blocked_keywords.join(', ');
  }

  private async saveChannelConfig(): Promise<void> {
    const info: PoolChannelInfo | undefined = this.currentChannelInfo();
    if (info === undefined || this.savingConfig) {
      return;
    }
    this.savingConfig = true;
    const rawParts: string[] = this.editBlockedText.split(/[,，\n]/);
    const blocked: string[] = [];
    for (let i = 0; i < rawParts.length; i++) {
      const s: string = rawParts[i].trim();
      if (s.length > 0) {
        blocked.push(s);
      }
    }
    const filters: PoolAutoPushFilters = {
      blocked_keywords: blocked,
      skip_compilations: this.editSkipComp,
      max_per_run: this.editMaxPerRun,
      require_links: this.editReqLinks
    };
    const patch: PoolChannelPatchBody = {
      enabled: this.editEnabled,
      dispatch_mode: this.editMode,
      poll_interval_minutes: this.editPollMin,
      auto_push_filters: filters
    };
    try {
      await ApiClient.updatePoolChannel(info.channel, patch);
      Haptics.tap();
      this.toast(`已保存「${info.name}」分池策略`);
      await this.load();
    } catch (_err) {
      this.toast('保存分池策略失败（需管理员权限）');
    }
    this.savingConfig = false;
  }

  private isSelected(id: number): boolean {
    return this.selectedIds.indexOf(id) >= 0;
  }

  private toggleSelect(id: number): void {
    const idx: number = this.selectedIds.indexOf(id);
    const next: number[] = this.selectedIds.slice();
    if (idx >= 0) {
      next.splice(idx, 1);
    } else {
      next.push(id);
    }
    this.selectedIds = next;
    Haptics.tap();
  }

  private selectAllPending(): void {
    const next: number[] = [];
    for (let i = 0; i < this.items.length; i++) {
      const st: string = this.items[i].state;
      if (st === 'new' || st === 'upgrade_available' || st === 'deferred') {
        next.push(this.items[i].id);
      }
    }
    this.selectedIds = next;
    Haptics.tap();
  }

  private async runBatchDecide(decision: string): Promise<void> {
    if (this.selectedIds.length === 0 || this.batchBusy) {
      return;
    }
    this.batchBusy = true;
    try {
      const res: PoolBatchDecideResult = await ApiClient.batchDecidePoolItems(
        this.selectedIds,
        decision,
        'harmony_batch_triage'
      );
      Haptics.tap();
      const label: string = decision === 'want' ? '加入想看' : (decision === 'tombstone' ? '移入墓碑' : '延后审片');
      this.toast(`已批量${label} ${res.updated_count} 部`);
      this.selectedIds = [];
      this.batchMode = false;
      await this.load();
    } catch (_err) {
      this.toast('批量提交失败，请重试');
    }
    this.batchBusy = false;
  }

  private copySelectedLinks(): void {
    const out: string[] = [];
    for (let i = 0; i < this.items.length; i++) {
      if (this.isSelected(this.items[i].id)) {
        const links: string[] = this.topLinks(this.items[i]);
        for (let j = 0; j < links.length; j++) {
          out.push(links[j]);
        }
      }
    }
    if (out.length === 0) {
      this.toast('所选影片暂无可复制的磁力/ED2K 链接');
      return;
    }
    this.copyText(out.join('\n'), `已复制所选 ${out.length} 条磁力/ED2K 链接`);
  }

  private allChannelTabs(): ChannelTab[] {
    const tabs: ChannelTab[] = [{ key: '', label: '全部来源' }];
    if (this.channels.length > 0) {
      for (let i = 0; i < this.channels.length; i++) {
        const c: PoolChannelInfo = this.channels[i];
        const badge: string = c.pending_count > 0 ? ` ${c.pending_count}` : '';
        const autoMark: string = c.dispatch_mode === 'auto_push' ? ' ⚡' : '';
        tabs.push({ key: c.channel, label: `${c.name}${badge}${autoMark}` });
      }
      return tabs;
    }
    return POOL_CHANNELS;
  }

  private swipeDeck(): PoolItem[] {
    const out: PoolItem[] = [];
    for (let i = 0; i < this.items.length; i++) {
      const st: string = this.items[i].state;
      if (st === 'new' || st === 'upgrade_available' || st === 'deferred' || st === 'pending') {
        out.push(this.items[i]);
      }
    }
    return out;
  }

  private async decide(item: PoolItem, decision: string): Promise<void> {
    if (this.busyId >= 0) {
      return;
    }
    this.busyId = item.id;
    Haptics.tap();
    try {
      await ApiClient.decidePoolItem(item.id, decision, 'harmony_pool_triage');
      const label: string = decision === 'want' ? '已加入想看' : (decision === 'tombstone' ? '已跳过并记入墓碑' : '已延后审片');
      this.toast(`${item.canonical_key} ${label}`);
      this.dragX = 0;
      await this.load();
    } catch (_err) {
      this.toast('提交决策失败，请重试');
    }
    this.busyId = -1;
  }

  private async restoreTombstone(key: string): Promise<void> {
    try {
      await ApiClient.restorePoolTombstone(key);
      this.toast(`已从墓碑恢复 ${key}`);
      await this.load();
    } catch (_err) {
      this.toast('恢复失败，请重试');
    }
  }

  private async copyText(text: string, label: string): Promise<void> {
    try {
      const data = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, text);
      await pasteboard.getSystemPasteboard().setData(data);
      Haptics.tap();
      this.toast(label);
    } catch (_err) {
      this.toast('复制失败');
    }
  }

  private stateBadgeLabel(state: string): string {
    if (state === 'upgrade_available') {
      return '可洗版';
    }
    if (state === 'wanted') {
      return '想看';
    }
    if (state === 'fulfilled') {
      return '已入库';
    }
    if (state === 'deferred') {
      return '稍后';
    }
    return '新候选';
  }

  private stateBadgeColor(state: string): string {
    if (state === 'upgrade_available') {
      return Theme.GOLD;
    }
    if (state === 'wanted') {
      return Theme.ACCENT_INK;
    }
    if (state === 'fulfilled') {
      return '#8EE6B4';
    }
    return Theme.TEXT_DIM;
  }

  private channelLabel(ch: string): string {
    for (let i = 0; i < this.channels.length; i++) {
      if (this.channels[i].channel === ch) {
        return this.channels[i].name;
      }
    }
    for (let i = 0; i < POOL_CHANNELS.length; i++) {
      if (POOL_CHANNELS[i].key === ch) {
        return POOL_CHANNELS[i].label;
      }
    }
    return ch || '未知来源';
  }

  private topLinks(item: PoolItem): string[] {
    const links: string[] = item.payload.links !== undefined ? item.payload.links : [];
    return links.slice(0, 3);
  }

  private barH(): number {
    return this.topInset + 46;
  }

  @Builder
  TitleBar() {
    Column() {
      Row({ space: 8 }) {
        GlassBack({
          mat: true,
          onTap: () => {
            if (this.showDownloads) {
              this.showDownloads = false;
            } else {
              router.back();
            }
          }
        })
        PageTitle({ text: this.showDownloads ? '下载中心' : '分来源订阅池', fs: 18 })
        Blank()
        if (this.showDownloads && Store.I.isAdmin()) {
          GlassCapsule({
            label: '本地保存',
            mat: true,
            onTap: () => {
              if (Store.I.isAdmin()) {
                router.pushUrl({ url: 'pages/LocalCopiesPage' }).catch(() => {
                  this.toast('无法打开本地保存，请稍后从「我的」重试');
                });
              }
            }
          })
        } else if (!this.showDownloads) {
          GlassCapsule({
          label: this.viewMode === 'swipe' ? '卡片墙' : '极速滑卡',
          active: this.viewMode === 'swipe',
          mat: true,
          onTap: () => {
            this.viewMode = this.viewMode === 'swipe' ? 'cards' : 'swipe';
            this.dragX = 0;
            this.load();
          }
          })
        }
      }
      .height(46)
      .alignItems(VerticalAlign.Center)
      .width('100%')
      .padding({ left: 8, right: Theme.PAGE_PAD })
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.topInset })
  }

  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleBar();
      },
      height: this.barH()
    };
  }

  @Builder
  UpgradeCompareBar(item: PoolItem) {
    if (item.state === 'upgrade_available' && item.payload.compare !== undefined &&
      (item.payload.compare.current_label || '').length > 0) {
      Row({ space: 6 }) {
        Text('可洗版')
          .fontSize(10)
          .fontWeight(FontWeight.Bold)
          .fontColor('#1A1105')
          .padding({ left: 7, right: 7, top: 2, bottom: 2 })
          .backgroundColor(Theme.GOLD)
          .borderRadius(Theme.R_PILL)
        Text(`${item.payload.compare.current_label || '现有版本'} → ${item.payload.compare.incoming_label || '更高画质'}`)
          .fontSize(11)
          .fontColor(Theme.GOLD)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)
      }
      .width('100%')
      .padding({ left: 10, right: 10, top: 7, bottom: 7 })
      .backgroundColor('#1FF2C14E')
      .border({ width: 0.75, color: '#45F2C14E' })
      .borderRadius(10)
    }
  }

  @Builder
  LinksSection(item: PoolItem) {
    if (this.topLinks(item).length > 0) {
      Column({ space: 6 }) {
        Row() {
          Text(`磁力 / ED2K 嗅探（Top ${this.topLinks(item).length}）`)
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
          Blank()
          Text('批量复制全部')
            .fontSize(11)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ACCENT_INK)
            .onClick(() => {
              this.copyText(this.topLinks(item).join('\n'), `已批量复制 ${this.topLinks(item).length} 条链接`);
            })
        }
        .width('100%')

        ForEach(this.topLinks(item), (lnk: string, idx: number) => {
          Row({ space: 8 }) {
            Text(lnk.startsWith('ed2k://') ? 'ED2K' : 'MAGNET')
              .fontSize(9.5)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.ACCENT_INK)
              .padding({ left: 6, right: 6, top: 2, bottom: 2 })
              .backgroundColor(Theme.accentAlpha(0.20))
              .borderRadius(6)
            Text(lnk)
              .fontSize(10.5)
              .fontColor(Theme.TEXT_FAINT)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
            Text('复制')
              .fontSize(11)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.TEXT)
              .padding({ left: 8, right: 8, top: 3, bottom: 3 })
              .backgroundColor(Theme.CARD_HI)
              .border({ width: 0.5, color: Theme.STROKE_HI })
              .borderRadius(Theme.R_PILL)
              .onClick(() => {
                this.copyText(lnk, '已复制磁力/ED2K 链接');
              })
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)
        }, (lnk: string, idx: number) => `lnk-${item.id}-${idx}`)
      }
      .width('100%')
      .padding(10)
      .backgroundColor('#121014')
      .border({ width: 0.5, color: Theme.STROKE })
      .borderRadius(12)
    }
  }

  @Builder
  PoolItemCard(item: PoolItem) {
    Column({ space: 10 }) {
      Row({ space: 12 }) {
        if (this.batchMode) {
          Stack({ alignContent: Alignment.Center }) {
            if (this.isSelected(item.id)) {
              Text('✓')
                .fontSize(12)
                .fontWeight(FontWeight.Bold)
                .fontColor(Theme.ON_ACCENT)
            }
          }
          .width(22)
          .height(22)
          .borderRadius(11)
          .backgroundColor(this.isSelected(item.id) ? Theme.ACCENT : '#14FFFFFF')
          .border({
            width: 1,
            color: this.isSelected(item.id) ? Theme.ACCENT : Theme.STROKE_HI
          })
        }
        if ((item.payload.poster_url || '').length > 0) {
          Image(Store.I.img(item.payload.poster_url || ''))
            .width(66)
            .height(94)
            .borderRadius(10)
            .objectFit(ImageFit.Cover)
            .backgroundColor(Theme.CARD_HI)
            .alt($r('app.media.placeholder'))
        } else {
          Stack({ alignContent: Alignment.Center }) {
            SymbolGlyph($r('sys.symbol.film'))
              .fontSize(22)
              .fontColor([Theme.TEXT_FAINT])
          }
          .width(66)
          .height(94)
          .borderRadius(10)
          .backgroundColor(Theme.CARD_HI)
          .border({ width: 0.5, color: Theme.STROKE })
        }

        Column({ space: 5 }) {
          Row({ space: 6 }) {
            Text(item.canonical_key)
              .fontSize(14)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
              .fontFeature('"tnum" 1')
            Text(this.stateBadgeLabel(item.state))
              .fontSize(10)
              .fontWeight(FontWeight.Medium)
              .fontColor(this.stateBadgeColor(item.state))
              .padding({ left: 7, right: 7, top: 2, bottom: 2 })
              .backgroundColor('#18FFFFFF')
              .borderRadius(Theme.R_PILL)
            Blank()
            Text(item.source_label || this.channelLabel(item.source_channel))
              .fontSize(10)
              .fontColor(Theme.TEXT_FAINT)
          }
          .width('100%')

          Text(item.title)
            .fontSize(12.5)
            .fontColor(Theme.TEXT_DIM)
            .maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .width('100%')

          if (item.ingest_note.length > 0) {
            Text(item.ingest_note)
              .fontSize(11)
              .fontColor(Theme.TEXT_FAINT)
              .maxLines(2)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .width('100%')
          }
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)
      }
      .width('100%')
      .alignItems(VerticalAlign.Top)

      this.UpgradeCompareBar(item)
      this.LinksSection(item)
      this.WaitingAndDelivery(item)

      if (item.state !== 'fulfilled') {
        Row({ space: 8 }) {
          Button('跳过入墓碑')
            .layoutWeight(1)
            .height(34)
            .backgroundColor('#1AFF5A5A')
            .border({ width: 0.5, color: '#38FF5A5A' })
            .borderRadius(Theme.R_PILL)
            .fontSize(12)
            .fontColor(Theme.DANGER)
            .onClick(() => {
              this.decide(item, 'tombstone');
            })
          Button('稍后再审')
            .layoutWeight(1)
            .height(34)
            .backgroundColor(Theme.CARD_HI)
            .border({ width: 0.5, color: Theme.STROKE })
            .borderRadius(Theme.R_PILL)
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
            .onClick(() => {
              this.decide(item, 'defer');
            })
          Button(item.state === 'wanted' ? '已标想看' : '想要')
            .layoutWeight(1)
            .height(34)
            .backgroundColor(Color.Transparent)
            .linearGradient(Theme.ctaGradient())
            .borderRadius(Theme.R_PILL)
            .fontSize(12)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ON_ACCENT)
            .onClick(() => {
              this.decide(item, 'want');
            })
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding(14)
    .backgroundColor(this.batchMode && this.isSelected(item.id) ? Theme.accentAlpha(0.12) : Theme.CARD)
    .border({
      width: this.batchMode && this.isSelected(item.id) ? 1.2 : 0.75,
      color: this.batchMode && this.isSelected(item.id) ? Theme.ACCENT : Theme.STROKE
    })
    .borderRadius(18)
    .onClick(() => {
      if (this.batchMode) {
        this.toggleSelect(item.id);
      }
    })
  }

  @Builder
  SwipeDeckView() {
    Column({ space: 16 }) {
      if (this.swipeDeck().length === 0) {
        Column({ space: 8 }) {
          Text('当前待审片队列已清空')
            .fontSize(15)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
          Text('新导入的油猴想看单、演员雷达或洗版候选会自动出现在这里')
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
            .textAlign(TextAlign.Center)
        }
        .width('100%')
        .padding({ top: 64, bottom: 64, left: 24, right: 24 })
        .backgroundColor(Theme.CARD)
        .borderRadius(20)
        .border({ width: 0.75, color: Theme.STROKE })
      } else {
        Text(`极速滑卡审片 · 剩余 ${this.swipeDeck().length} 部（右滑想要 / 左滑跳过入墓碑）`)
          .fontSize(11.5)
          .fontColor(Theme.TEXT_DIM)
          .fontFeature('"tnum" 1')

        Stack({ alignContent: Alignment.Top }) {
          Column({ space: 12 }) {
            if ((this.swipeDeck()[this.swipeIdx % this.swipeDeck().length].payload.poster_url || '').length > 0) {
              Image(Store.I.img(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length].payload.poster_url || ''))
                .width('100%')
                .height(310)
                .borderRadius(14)
                .objectFit(ImageFit.Cover)
                .backgroundColor(Theme.CARD_HI)
                .alt($r('app.media.placeholder'))
            } else {
              Stack({ alignContent: Alignment.Center }) {
                SymbolGlyph($r('sys.symbol.film'))
                  .fontSize(44)
                  .fontColor([Theme.TEXT_FAINT])
              }
              .width('100%')
              .height(240)
              .borderRadius(14)
              .backgroundColor(Theme.CARD_HI)
            }

            Row({ space: 8 }) {
              Text(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length].canonical_key)
                .fontSize(18)
                .fontWeight(FontWeight.Bold)
                .fontColor(Theme.TEXT)
              Text(this.stateBadgeLabel(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length].state))
                .fontSize(10.5)
                .fontColor(this.stateBadgeColor(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length].state))
                .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                .backgroundColor('#18FFFFFF')
                .borderRadius(Theme.R_PILL)
            }
            .width('100%')

            Text(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length].title)
              .fontSize(13.5)
              .fontColor(Theme.TEXT_DIM)
              .maxLines(2)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .width('100%')

            this.UpgradeCompareBar(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length])
            this.LinksSection(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length])
          }
          .width('100%')
          .padding(14)

          if (this.dragX > 36) {
            Text('想要 ✓')
              .fontSize(16)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.ON_ACCENT)
              .padding({ left: 14, right: 14, top: 6, bottom: 6 })
              .backgroundColor(Theme.ACCENT)
              .borderRadius(Theme.R_PILL)
              .margin({ top: 24 })
          } else if (this.dragX < -36) {
            Text('入墓碑 ✕')
              .fontSize(16)
              .fontWeight(FontWeight.Bold)
              .fontColor('#FFFFFF')
              .padding({ left: 14, right: 14, top: 6, bottom: 6 })
              .backgroundColor(Theme.DANGER)
              .borderRadius(Theme.R_PILL)
              .margin({ top: 24 })
          }

        }
        .width('100%')
        .backgroundColor(Theme.CARD)
        .border({ width: 1, color: this.dragX < -24 ? '#66FF5A5A' : Theme.inkAlpha(0.38) })
        .borderRadius(22)
        .clip(true)
        .translate({ x: this.dragX, y: 0 })
        .rotate({ angle: Math.max(-12, Math.min(12, this.dragX / 16)) })
        .animation({ curve: curves.springMotion(0.32, 0.85) })
        .gesture(
          PanGesture({ direction: PanDirection.Horizontal })
            .onActionUpdate((ev: GestureEvent) => {
              this.dragX = ev.offsetX;
            })
            .onActionEnd((ev: GestureEvent) => {
              const cur: PoolItem = this.swipeDeck()[this.swipeIdx % this.swipeDeck().length];
              if (ev.offsetX > 95) {
                this.decide(cur, 'want');
              } else if (ev.offsetX < -95) {
                this.decide(cur, 'tombstone');
              } else {
                this.dragX = 0;
              }
            })
        )

        Row({ space: 12 }) {
          Button('✕ 跳过入墓碑')
            .layoutWeight(1)
            .height(44)
            .backgroundColor('#1EFF5A5A')
            .border({ width: 0.75, color: '#45FF5A5A' })
            .borderRadius(22)
            .fontColor(Theme.DANGER)
            .fontSize(13)
            .fontWeight(FontWeight.Medium)
            .onClick(() => {
              this.decide(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length], 'tombstone');
            })
          Button('稍后')
            .width(78)
            .height(44)
            .backgroundColor(Theme.CARD)
            .border({ width: 0.75, color: Theme.STROKE_HI })
            .borderRadius(22)
            .fontColor(Theme.TEXT_DIM)
            .fontSize(13)
            .onClick(() => {
              this.decide(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length], 'defer');
            })
          Button('♥ 想要')
            .layoutWeight(1)
            .height(44)
            .backgroundColor(Color.Transparent)
            .linearGradient(Theme.ctaGradient())
            .borderRadius(22)
            .fontColor(Theme.ON_ACCENT)
            .fontSize(13.5)
            .fontWeight(FontWeight.Medium)
            .onClick(() => {
              this.decide(this.swipeDeck()[this.swipeIdx % this.swipeDeck().length], 'want');
            })
        }
        .width('100%')
      }
    }
    .width('100%')
  }

  @Builder
  ChannelPolicyCard(info: PoolChannelInfo) {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        Column({ space: 2 }) {
          Row({ space: 6 }) {
            Text(info.name)
              .fontSize(13.5)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
            Text(info.dispatch_mode === 'auto_push' ? '自动直推' : '人工审片')
              .fontSize(10)
              .fontWeight(FontWeight.Medium)
              .fontColor(info.dispatch_mode === 'auto_push' ? Theme.ON_ACCENT : Theme.ACCENT_INK)
              .padding({ left: 7, right: 7, top: 2, bottom: 2 })
              .backgroundColor(info.dispatch_mode === 'auto_push' ? Theme.ACCENT : Theme.accentAlpha(0.18))
              .borderRadius(Theme.R_PILL)
            if (!info.enabled) {
              Text('已停用')
                .fontSize(10)
                .fontColor(Theme.DANGER)
                .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                .backgroundColor('#24FF5A5A')
                .borderRadius(Theme.R_PILL)
            }
          }
          Text(`待审 ${info.pending_count} · 想看 ${info.wanted_count} · 周期 ${info.poll_interval_minutes > 0 ? `${Math.round(info.poll_interval_minutes / 60)}h` : '手动/推送'}`)
            .fontSize(10.5)
            .fontColor(Theme.TEXT_FAINT)
            .fontFeature('"tnum" 1')
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)

        Text(this.configOpen ? '收起策略' : '分池策略')
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.ACCENT_INK)
          .padding({ left: 10, right: 10, top: 5, bottom: 5 })
          .backgroundColor('#14FFFFFF')
          .border({ width: 0.5, color: Theme.inkAlpha(0.35) })
          .borderRadius(Theme.R_PILL)
          .onClick(() => {
            this.syncChannelEditor();
            this.configOpen = !this.configOpen;
          })
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      if (this.configOpen) {
        Column({ space: 10 }) {
          Row() {
            Text('启用此来源子池')
              .fontSize(12.5)
              .fontColor(Theme.TEXT)
            Blank()
            Toggle({ type: ToggleType.Switch, isOn: this.editEnabled })
              .selectedColor(Theme.ACCENT)
              .onChange((v: boolean) => {
                this.editEnabled = v;
              })
          }
          .width('100%')

          Row({ space: 8 }) {
            Text('分发模式')
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            ForEach(['manual_review', 'auto_push'], (m: string) => {
              Text(m === 'auto_push' ? '⚡ 自动直推' : '人工审片')
                .fontSize(11)
                .fontWeight(this.editMode === m ? FontWeight.Medium : FontWeight.Normal)
                .fontColor(this.editMode === m ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                .backgroundColor(this.editMode === m ? Theme.ACCENT : Theme.CARD_HI)
                .borderRadius(Theme.R_PILL)
                .onClick(() => {
                  this.editMode = m;
                })
            }, (m: string) => `dm-${m}-${this.editMode === m ? 1 : 0}`)
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)

          Row({ space: 6 }) {
            Text('自动检查频率')
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            ForEach([0, 360, 720, 1440], (iv: number) => {
              Text(iv === 0 ? '手动' : `${iv / 60}h`)
                .fontSize(11)
                .fontColor(this.editPollMin === iv ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                .backgroundColor(this.editPollMin === iv ? Theme.accentAlpha(0.22) : Theme.CARD_HI)
                .borderRadius(Theme.R_PILL)
                .onClick(() => {
                  this.editPollMin = iv;
                })
            }, (iv: number) => `piv-${iv}-${this.editPollMin === iv ? 1 : 0}`)
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)

          if (this.editMode === 'auto_push') {
            Column({ space: 8 }) {
              Row() {
                Text('自动跳过合集/总集篇')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                Blank()
                Toggle({ type: ToggleType.Switch, isOn: this.editSkipComp })
                  .selectedColor(Theme.ACCENT)
                  .onChange((v: boolean) => {
                    this.editSkipComp = v;
                  })
              }
              .width('100%')

              Row() {
                Text('仅当嗅探到磁力/ED2K 时直推')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                Blank()
                Toggle({ type: ToggleType.Switch, isOn: this.editReqLinks })
                  .selectedColor(Theme.ACCENT)
                  .onChange((v: boolean) => {
                    this.editReqLinks = v;
                  })
              }
              .width('100%')

              Row({ space: 6 }) {
                Text('单轮直推上限')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                Blank()
                ForEach([5, 10, 20, 50], (cap: number) => {
                  Text(`${cap}`)
                    .fontSize(11)
                    .fontFeature('"tnum" 1')
                    .fontColor(this.editMaxPerRun === cap ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                    .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                    .backgroundColor(this.editMaxPerRun === cap ? Theme.accentAlpha(0.22) : Theme.CARD_HI)
                    .borderRadius(Theme.R_PILL)
                    .onClick(() => {
                      this.editMaxPerRun = cap;
                    })
                }, (cap: number) => `cap-${cap}-${this.editMaxPerRun === cap ? 1 : 0}`)
              }
              .width('100%')

              TextInput({ text: this.editBlockedText, placeholder: '屏蔽关键词（逗号分隔，命中则跳过直推）' })
                .height(36)
                .backgroundColor('#141114')
                .border({ width: 0.75, color: Theme.STROKE })
                .borderRadius(10)
                .fontColor(Theme.TEXT)
                .fontSize(12)
                .placeholderColor(Theme.TEXT_FAINT)
                .onChange((v: string) => {
                  this.editBlockedText = v;
                })
            }
            .width('100%')
            .padding(10)
            .backgroundColor('#121014')
            .borderRadius(12)
          }

          if (Store.I.isAdmin()) {
            Button(this.savingConfig ? '保存中…' : '保存分池策略')
              .width('100%')
              .height(36)
              .backgroundColor(Color.Transparent)
              .linearGradient(Theme.ctaGradient())
              .fontColor(Theme.ON_ACCENT)
              .fontSize(12.5)
              .fontWeight(FontWeight.Medium)
              .borderRadius(Theme.R_PILL)
              .enabled(!this.savingConfig)
              .onClick(() => {
                this.saveChannelConfig();
              })
          } else {
            Text('当前为成员账号，仅管理员可修改子池自动直推策略')
              .fontSize(11)
              .fontColor(Theme.TEXT_FAINT)
              .width('100%')
          }
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding(12)
    .backgroundColor(Theme.CARD)
    .border({ width: 0.75, color: Theme.inkAlpha(0.32) })
    .borderRadius(16)
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Bottom }) {
        Stack({ alignContent: Alignment.Top }) {
          SettingsAmbientGlow()

          if (this.showDownloads) {
            Column() {
              DownloadCenter({ onClose: () => { this.showDownloads = false; } })
            }.padding({ top: this.barH() + 6 }).width('100%').height('100%')
          } else {
          Scroll() {
            Column({ space: 12 }) {
              Column().height(this.barH() + 6)
              Row() {
                GlassCapsule({ label: '下载中心', mat: true, onTap: () => { this.showDownloads = true; } })
              }.width('100%').justifyContent(FlexAlign.End)

              // 库存物理分离提示条 + 视图三段切换 + 批量挑选开关
              Column({ space: 10 }) {
                Row({ space: 8 }) {
                  Text('与正式片库物理分离 · 支持按子池配置自动直推与批量审片')
                    .fontSize(11)
                    .lineHeight(16)
                    .fontColor(Theme.TEXT_DIM)
                    .layoutWeight(1)
                  if (this.viewMode === 'cards' && this.items.length > 0) {
                    Text(this.batchMode ? '退出多选' : '批量挑选')
                      .fontSize(11)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(this.batchMode ? Theme.ON_ACCENT : Theme.ACCENT_INK)
                      .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                      .backgroundColor(this.batchMode ? Theme.ACCENT : Theme.accentAlpha(0.18))
                      .borderRadius(Theme.R_PILL)
                      .onClick(() => {
                        this.batchMode = !this.batchMode;
                        this.selectedIds = [];
                      })
                  }
                }
                .width('100%')
                .alignItems(VerticalAlign.Center)

                Row({ space: 6 }) {
                  ForEach(['cards', 'swipe', 'tombstones'], (m: string) => {
                    Text(m === 'cards' ? '卡片墙' : (m === 'swipe' ? '极速滑卡' : '墓碑台账'))
                      .layoutWeight(1)
                      .height(32)
                      .textAlign(TextAlign.Center)
                      .fontSize(12)
                      .fontWeight(this.viewMode === m ? FontWeight.Medium : FontWeight.Normal)
                      .fontColor(this.viewMode === m ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                      .backgroundColor(this.viewMode === m ? Theme.accentAlpha(0.22) : Theme.CARD_HI)
                      .border({
                        width: 0.75,
                        color: this.viewMode === m ? Theme.inkAlpha(0.48) : Theme.STROKE
                      })
                      .borderRadius(Theme.R_PILL)
                      .onClick(() => {
                        this.viewMode = m;
                        this.batchMode = false;
                        this.selectedIds = [];
                        this.dragX = 0;
                        this.load();
                      })
                  }, (m: string) => `pm-${m}-${this.viewMode === m ? 1 : 0}`)
                }
                .width('100%')
              }
              .width('100%')
              .padding(12)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE })
              .borderRadius(16)

              if (this.viewMode !== 'tombstones') {
                Scroll() {
                  Row({ space: 8 }) {
                    ForEach(this.allChannelTabs(), (ch: ChannelTab) => {
                      Text(ch.label)
                        .fontSize(11.5)
                        .fontWeight(this.channel === ch.key ? FontWeight.Medium : FontWeight.Normal)
                        .fontColor(this.channel === ch.key ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                        .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                        .backgroundColor(this.channel === ch.key ? Theme.ACCENT : Theme.CARD)
                        .border({
                          width: 0.75,
                          color: this.channel === ch.key ? Theme.ACCENT : Theme.STROKE
                        })
                        .borderRadius(Theme.R_PILL)
                        .onClick(() => {
                          this.channel = ch.key;
                          this.poolOffset = 0;
                          this.configOpen = false;
                          this.swipeIdx = 0;
                          this.selectedIds = [];
                          this.syncChannelEditor();
                          this.load();
                        })
                    }, (ch: ChannelTab) => `ch-${ch.key}-${ch.label}-${this.channel === ch.key ? 1 : 0}`)
                  }
                }
                .scrollable(ScrollDirection.Horizontal)
                .scrollBar(BarState.Off)
                .width('100%')

                this.PoolNavigation()
                if (this.currentChannelInfo() !== undefined && !this.currentChannelInfo()?.read_only) {
                  this.ChannelPolicyCard(this.currentChannelInfo() as PoolChannelInfo)
                }

                if (this.batchMode && this.viewMode === 'cards') {
                  Row({ space: 8 }) {
                    Text(`已选 ${this.selectedIds.length} 部`)
                      .fontSize(12)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.TEXT)
                      .fontFeature('"tnum" 1')
                    Blank()
                    Text('全选本页待审')
                      .fontSize(11.5)
                      .fontColor(Theme.ACCENT_INK)
                      .onClick(() => {
                        this.selectAllPending();
                      })
                    Text('清空')
                      .fontSize(11.5)
                      .fontColor(Theme.TEXT_DIM)
                      .onClick(() => {
                        this.selectedIds = [];
                      })
                  }
                  .width('100%')
                  .padding({ left: 4, right: 4 })
                }
              }

            if (this.errMsg.length > 0) {
              Text(this.errMsg)
                .fontSize(12.5)
                .fontColor(Theme.DANGER)
                .width('100%')
                .padding(14)
                .backgroundColor(Theme.CARD)
                .borderRadius(14)
            } else if (this.loading) {
              Text('正在同步订阅池…')
                .fontSize(13)
                .fontColor(Theme.TEXT_DIM)
                .padding({ top: 36 })
            } else if (this.viewMode === 'tombstones') {
              if (this.tombstones.length === 0) {
                Text('墓碑台账为空（左滑跳过的候选会记录在这里，防止跨源重复打扰）')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                  .padding(24)
                  .textAlign(TextAlign.Center)
                  .backgroundColor(Theme.CARD)
                  .borderRadius(16)
              } else {
                ForEach(this.tombstones, (t: PoolTombstone) => {
                  Row({ space: 10 }) {
                    Column({ space: 3 }) {
                      Text(t.canonical_key)
                        .fontSize(14)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.TEXT)
                      Text(`${this.channelLabel(t.source_channel)} · ${t.reason || '已跳过'}`)
                        .fontSize(11)
                        .fontColor(Theme.TEXT_FAINT)
                    }
                    .alignItems(HorizontalAlign.Start)
                    .layoutWeight(1)

                    Button('恢复')
                      .height(30)
                      .padding({ left: 12, right: 12 })
                      .backgroundColor(Theme.accentAlpha(0.20))
                      .border({ width: 0.5, color: Theme.inkAlpha(0.45) })
                      .borderRadius(Theme.R_PILL)
                      .fontSize(11.5)
                      .fontColor(Theme.ACCENT_INK)
                      .onClick(() => {
                        this.restoreTombstone(t.canonical_key);
                      })
                  }
                  .width('100%')
                  .padding(14)
                  .backgroundColor(Theme.CARD)
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(16)
                }, (t: PoolTombstone) => `tomb-${t.canonical_key}`)
              }
            } else if (this.viewMode === 'swipe') {
              this.SwipeDeckView()
            } else if (this.items.length === 0) {
              Column({ space: 8 }) {
                Text('订阅池暂无候选影片')
                  .fontSize(14)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                Text('可使用油猴伴侣一键导入想看单，或在演员雷达中自动捕获新作')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                  .textAlign(TextAlign.Center)
              }
              .width('100%')
              .padding(32)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE })
              .borderRadius(18)
            } else {
              ForEach(this.items, (it: PoolItem) => {
                this.PoolItemCard(it)
              }, (it: PoolItem) => `pool-${it.id}-${it.state}-${it.updated_at}-${it.delivery?.state}-${this.targetLabel(it)}-${this.batchMode ? 1 : 0}-${this.isSelected(it.id) ? 1 : 0}-${this.choices !== null ? 1 : 0}`)
            }

            if (this.batchMode && this.selectedIds.length > 0) {
              Column().height(72)
            }
          }
          .width('100%')
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() })
        }
        .width('100%')
        .height('100%')
        .scrollBar(BarState.Off)
        .edgeEffect(EdgeEffect.Spring)
          }
      }
      .width('100%')
      .height('100%')

      if (!this.showDownloads && this.batchMode && this.selectedIds.length > 0) {
        Row({ space: 8 }) {
          Button(this.batchBusy ? '处理中…' : `想要 (${this.selectedIds.length})`)
            .layoutWeight(1)
            .height(42)
            .backgroundColor(Color.Transparent)
            .linearGradient(Theme.ctaGradient())
            .fontColor(Theme.ON_ACCENT)
            .fontSize(13)
            .fontWeight(FontWeight.Medium)
            .borderRadius(21)
            .enabled(!this.batchBusy)
            .onClick(() => {
              this.runBatchDecide('want');
            })
          Button('入墓碑')
            .height(42)
            .padding({ left: 14, right: 14 })
            .backgroundColor('#24FF5A5A')
            .border({ width: 0.75, color: '#55FF5A5A' })
            .fontColor(Theme.DANGER)
            .fontSize(12.5)
            .borderRadius(21)
            .enabled(!this.batchBusy)
            .onClick(() => {
              this.runBatchDecide('tombstone');
            })
          Button('复制磁力')
            .height(42)
            .padding({ left: 12, right: 12 })
            .backgroundColor(Theme.CARD_HI)
            .border({ width: 0.75, color: Theme.STROKE_HI })
            .fontColor(Theme.TEXT)
            .fontSize(12)
            .borderRadius(21)
            .onClick(() => {
              this.copySelectedLinks();
            })
        }
        .width('100%')
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 10, bottom: Theme.pageBottomSafe() + 6 })
        .backgroundColor('#EE0E0D12')
        .border({ width: { top: 0.75 }, color: Theme.STROKE })
      }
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
