import { curves, promptAction, router } from '@kit.ArkUI';
import { pasteboard } from '@kit.BasicServicesKit';
import {
  ApiClient, PoolAutoPushFilters, PoolBatchDecideResult, PoolChannelInfo, PoolChannelsResult, PoolItem, PoolTombstone
} from '../common/ApiClient';
import { Haptics } from '../common/Haptics';
import { setPageFullScreen } from '../common/PageFullscreen';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { GlassBack, GlassCapsule, PageTitle } from '../view/GlassKit';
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
  @State viewMode: string = 'cards'; // cards | swipe | tombstones
  @State channel: string = '';
  @State channels: PoolChannelInfo[] = [];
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
    this.load();
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
  }

  private toast(msg: string): void {
    try {
      promptAction.showToast({ message: msg, duration: 2000 });
    } catch (_ignored) {
      // ignore
    }
  }

  private async load(): Promise<void> {
    this.loading = true;
    this.errMsg = '';
    try {
      // 同步拉取全部分池清单与各自策略
      try {
        const chRes: PoolChannelsResult = await ApiClient.listPoolChannels();
        this.channels = chRes.channels;
        this.syncChannelEditor();
      } catch (_ignored) {
        // 兼容老服务端无 /api/v1/pool/channels
      }
      if (this.viewMode === 'tombstones') {
        this.tombstones = await ApiClient.listPoolTombstones();
      } else {
        const res = await ApiClient.listPoolItems(this.channel, '', 100);
        this.items = res.items;
        this.counts = res.counts_by_state;
        this.selectedIds = [];
        if (this.swipeIdx >= this.swipeDeck().length) {
          this.swipeIdx = 0;
        }
      }
    } catch (_err) {
      this.errMsg = '加载订阅池失败，请检查服务器连接与登录状态';
    }
    this.loading = false;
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
            router.back();
          }
        })
        PageTitle({ text: '分来源订阅池', fs: 18 })
        Blank()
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
            Text(this.channelLabel(item.source_channel))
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
            Text('轮询间隔')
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

          Scroll() {
            Column({ space: 12 }) {
              Column().height(this.barH() + 6)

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

                if (this.currentChannelInfo() !== undefined) {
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
                    Text('全选待审')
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
              }, (it: PoolItem) => `pool-${it.id}-${it.state}-${it.updated_at}-${this.batchMode ? 1 : 0}-${this.isSelected(it.id) ? 1 : 0}`)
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
      .width('100%')
      .height('100%')

      if (this.batchMode && this.selectedIds.length > 0) {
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
