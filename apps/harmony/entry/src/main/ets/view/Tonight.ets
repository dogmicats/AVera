import { httpPost } from '../common/Http';
import { DetailParams, MediaItem } from '../common/Types';
import { safeItem } from '../common/Safe';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { Tonight } from '../common/Tonight';
import { addWatchLater } from '../ext/watchlater/WatchLaterApi';
import { PosterCard } from './PosterCard';

interface TonightReq { ids: number[]; }
interface TonightRawItem extends MediaItem { source_count: number; is_online: boolean; watch_later: boolean; }
interface TonightResp { items?: TonightRawItem[]; }

class TonightEntry {
  id: number; item: MediaItem; sourceCount: number; isOnline: boolean; watchLater: boolean; runtime: number; actorsText: string; tagsText: string;
  constructor(id: number, item: MediaItem, sourceCount: number, isOnline: boolean, watchLater: boolean, runtime: number, actorsText: string, tagsText: string) {
    this.id = id; this.item = item; this.sourceCount = sourceCount; this.isOnline = isOnline;
    this.watchLater = watchLater; this.runtime = runtime; this.actorsText = actorsText; this.tagsText = tagsText;
  }
}

function isAuthed(): boolean { return Store.I.token.trim().length > 0 && Store.I.user.trim().length > 0; }
@Component
export struct TonightButton {
  @Prop itemId: number = 0;
  @Prop saved: boolean = false;
  compact: boolean = false;
  saveLater?: () => void;
  private held: boolean = false;
  private available: boolean = false;

  aboutToAppear(): void { this.available = true; }
  aboutToDisappear(): void { this.available = false; }
  @StorageProp('averaTonightEpoch') epoch: number = 0;
  @State sheetOpen: boolean = false;

  @Builder
  sheetBuilder() { TonightSheetContent({ onClose: () => { this.sheetOpen = false; } }) }

  private async longPress(): Promise<void> {
    if (!isAuthed() || this.sheetOpen) { return; }
    if (!this.saveLater) {
      if (!Tonight.isEmpty()) { this.sheetOpen = true; }
      return;
    }
    const session: AccountSession = Store.I.captureSession();
    const id: number = this.itemId;
    const saved: boolean = this.saved;
    try {
      const result = await this.getUIContext().getPromptAction().showDialog({
        title: '稍后再看',
        message: saved ? '从稍后再看中移除这部影片？' : '在「我的 → 稍后再看」中长期保留这部影片？',
        buttons: [
          { text: '取消', color: Theme.TEXT_DIM },
          { text: saved ? '移除' : '留到以后', color: Theme.ACCENT }
        ]
      });
      if (result.index === 1 && this.available && this.saveLater && Store.I.isSessionCurrent(session) &&
        id === this.itemId && this.saved === saved) { this.saveLater(); }
    } catch (_) {}
  }

  private added(): boolean { return this.epoch >= 0 && Tonight.contains(this.itemId); }

  build() {
    Row() {
      if (this.epoch >= 0 && isAuthed() && this.itemId > 0) {
        Text(this.compact ? (this.added() ? '✓' : '+') : (this.added() ? `已加入 · ${Tonight.count()}` : '加入今晚'))
          .accessibilityText(this.added() ? '已在今晚候选，点击移出' : '加入今晚候选')
          .accessibilityDescription(this.saveLater ? '长按管理稍后再看' : '长按查看今晚候选')
          .fontSize(this.compact ? 18 : 12).fontWeight(FontWeight.Medium).fontColor(this.added() ? Theme.ACCENT : Theme.TEXT)
          .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).textAlign(TextAlign.Center)
          .width(this.compact ? 34 : '100%').height(this.compact ? 34 : 38).padding({ left: 4, right: 4 })
          .backgroundColor(this.added() ? Theme.ACCENT_SOFT : Theme.CARD_HI).borderRadius(Theme.R_PILL)
          .border({ width: 1, color: this.added() ? Theme.ACCENT : Theme.TEXT_FAINT })
          .onTouch((e: TouchEvent) => { if (e.type === TouchType.Down) { this.held = false; } })
          .onClick(() => {
            if (this.held) { this.held = false; return; }
            if (isAuthed()) { Tonight.toggleWithFeedback(this.itemId, this.getUIContext()); }
          })
          .gesture(LongPressGesture({ repeat: false }).onAction(() => {
            this.held = true;
            this.longPress();
          }))
      }
    }
    .bindSheet($$this.sheetOpen, this.sheetBuilder(), {
      height: SheetSize.LARGE, mode: SheetMode.EMBEDDED, dragBar: true, showClose: false, backgroundColor: Theme.BG_RAISED,
      onDisappear: () => { this.sheetOpen = false; },
    })
  }
}

@Component
export struct TonightLauncher {
  @StorageProp('averaTonightEpoch') epoch: number = 0;
  @State sheetOpen: boolean = false;

  @Builder
  sheetBuilder() { TonightSheetContent({ onClose: () => { this.sheetOpen = false; } }) }

  build() {
    Row() {
      if (this.epoch >= 0 && isAuthed() && Tonight.count() > 0) {
        Row({ space: 5 }) {
          Text('今晚').fontSize(12).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
            .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text(`${this.epoch >= 0 ? Tonight.count() : 0}`).fontSize(11).fontWeight(FontWeight.Bold).fontColor(Theme.ON_ACCENT)
            .padding({ left: 6, right: 6, top: 1, bottom: 1 }).backgroundColor(Theme.ACCENT).borderRadius(9).maxLines(1)
        }
        .height(34).padding({ left: 10, right: 8 }).backgroundColor(Theme.BG_RAISED).borderRadius(Theme.R_PILL)
        .accessibilityText(`今晚候选，共 ${this.epoch >= 0 ? Tonight.count() : 0} 部`)
        .border({ width: 1, color: Theme.ACCENT })
        .onClick(() => { if (!this.sheetOpen && isAuthed()) { this.sheetOpen = true; } })
      }
    }
    .bindSheet($$this.sheetOpen, this.sheetBuilder(), {
      height: SheetSize.LARGE, mode: SheetMode.EMBEDDED, dragBar: true, showClose: false, backgroundColor: Theme.BG_RAISED,
      onDisappear: () => { this.sheetOpen = false; },
    })
  }
}

@Component
struct TonightSheetContent {
  onClose: () => void = () => {};
  @StorageProp('averaTonightEpoch') @Watch('onEpochChange') epoch: number = 0;
  @State rows: TonightEntry[] = [];
  @State loading: boolean = false;
  @State errorMsg: string = '';
  @State noticeMsg: string = '';
  @State openingId: number = 0;
  @State savingIds: number[] = [];
  @State savedIds: number[] = [];

  private alive: boolean = false;
  private boundSession: AccountSession | null = null;
  private reqSeq: number = 0;
  private detailsRevision: number = 0;
  private entryMap: Map<number, TonightEntry> = new Map<number, TonightEntry>();
  private inFlight: Set<number> = new Set<number>();

  aboutToAppear(): void {
    this.alive = true;
    if (!isAuthed()) { this.onClose(); return; }
    this.boundSession = Store.I.captureSession();
    this.detailsRevision = Tonight.detailsRevision();
    this.syncFromQueue(true);
  }

  aboutToDisappear(): void {
    this.alive = false; this.reqSeq += 1; this.inFlight.clear(); this.entryMap.clear(); this.boundSession = null;
  }

  private isSessionValid(): boolean {
    return this.alive && this.boundSession !== null && Store.I.isSessionCurrent(this.boundSession) && isAuthed();
  }

  onEpochChange(): void {
    if (!this.alive) { return; }
    if (!this.isSessionValid()) {
      this.reqSeq += 1; this.inFlight.clear(); this.entryMap.clear();
      this.rows = []; this.loading = false; this.errorMsg = ''; this.noticeMsg = '';
      this.openingId = 0; this.savingIds = []; this.savedIds = []; this.onClose(); return;
    }
    const changed: boolean = this.detailsRevision !== Tonight.detailsRevision();
    this.detailsRevision = Tonight.detailsRevision();
    this.syncFromQueue(changed);
  }

  private rebuildRows(ids: number[]): void {
    const next: TonightEntry[] = [];
    for (let i = 0; i < ids.length; i++) {
      const entry: TonightEntry | undefined = this.entryMap.get(ids[i]);
      if (entry !== undefined) { next.push(entry); }
    }
    this.rows = next;
  }

  private syncFromQueue(forceFetch: boolean): void {
    const staleKeys: number[] = [];
    this.entryMap.forEach((_: TonightEntry, k: number) => { if (!Tonight.contains(k)) { staleKeys.push(k); } });
    for (let i = 0; i < staleKeys.length; i++) { this.entryMap.delete(staleKeys[i]); }
    const ids: number[] = Tonight.ids();
    this.rebuildRows(ids);
    if (ids.length === 0) { this.reqSeq += 1; this.inFlight.clear(); this.loading = false; this.errorMsg = ''; return; }
    let needFetch: boolean = forceFetch;
    for (let i = 0; i < ids.length && !needFetch; i++) {
      if (!this.entryMap.has(ids[i]) && !this.inFlight.has(ids[i])) { needFetch = true; }
    }
    if (needFetch) { this.fetchCandidates(); }
  }

  private async fetchCandidates(): Promise<void> {
    const bound: AccountSession | null = this.boundSession;
    if (!this.isSessionValid() || bound === null) { this.onClose(); return; }
    const reqIds: number[] = Tonight.ids();
    if (reqIds.length === 0) { this.rows = []; this.loading = false; this.errorMsg = ''; return; }
    const tokenSeq: number = ++this.reqSeq;
    const reqRev: number = Tonight.revision();
    const reqSet: Set<number> = new Set<number>(reqIds);
    this.inFlight = reqSet; this.loading = true; this.errorMsg = '';
    try {
      const reqBody: TonightReq = { ids: reqIds };
      const text: string = await httpPost(`${Store.I.user}/api/v1/discovery/tonight`, Store.I.token, JSON.stringify(reqBody));
      if (!this.alive || tokenSeq !== this.reqSeq || !Store.I.isSessionCurrent(bound)) { return; }
      const parsed: TonightResp = JSON.parse(text) as TonightResp;
      if (parsed === undefined || parsed === null || !Array.isArray(parsed.items)) {
        this.inFlight.clear(); this.loading = false; this.errorMsg = '候选数据异常，请重试'; return;
      }
      const validMap: Map<number, TonightEntry> = new Map<number, TonightEntry>();
      const validIds: Set<number> = new Set<number>();
      for (let i = 0; i < parsed.items.length; i++) {
        const raw: TonightRawItem = parsed.items[i];
        if (raw === undefined || raw === null) { continue; }
        const item: MediaItem = safeItem(raw);
        const id: number = item.id;
        if (raw.id !== id || id <= 0 || !reqSet.has(id) ||
          !Number.isInteger(raw.source_count) || raw.source_count < 0 ||
          typeof raw.is_online !== 'boolean' || typeof raw.watch_later !== 'boolean') { continue; }
        if (!item.cover_hint) {
          item.cover_hint = { creator: '', title: item.title || item.number, group: '', detail: '',
            variant: id % 6, cloud: false };
        }
        const srcCount: number = Math.max(0, Math.trunc(Number(raw.source_count) || 0));
        const online: boolean = srcCount > 0 && raw.is_online === true;
        const later: boolean = raw.watch_later === true;
        const rt: number = Math.max(0, Math.trunc(Number(raw.runtime) || 0));
        const actors: string = Array.isArray(item.actors) ? item.actors.slice(0, 2).join(' / ') : '';
        const tags: string = Array.isArray(item.tags) ? item.tags.slice(0, 3).join(' · ') : '';
        validMap.set(id, new TonightEntry(id, item, srcCount, online, later, rt, actors, tags));
        validIds.add(id);
      }
      if (validIds.size !== parsed.items.length) {
        this.inFlight.clear(); this.loading = false; this.errorMsg = '候选解析失败，请重试'; return;
      }
      if (reqRev !== Tonight.revision()) {
        this.inFlight.clear();
        await this.fetchCandidates();
        return;
      }
      for (let i = 0; i < reqIds.length; i++) {
        const id: number = reqIds[i];
        const entry: TonightEntry | undefined = validMap.get(id);
        if (entry !== undefined) { this.entryMap.set(id, entry); } else { this.entryMap.delete(id); }
      }
      this.inFlight.clear(); this.loading = false; this.errorMsg = '';
      this.savedIds = this.savedIds.filter((id: number) => validMap.get(id)?.watchLater === true);
      this.rebuildRows(Tonight.ids());
      Tonight.removeMissing(reqIds, validIds, reqRev);
    } catch (_) {
      if (!this.alive || tokenSeq !== this.reqSeq || !Store.I.isSessionCurrent(bound)) { return; }
      this.inFlight.clear(); this.loading = false; this.errorMsg = '加载候选失败，请重试';
    }
  }

  private isSaved(row: TonightEntry): boolean { return row.watchLater || this.savedIds.indexOf(row.id) >= 0; }
  private isSaving(id: number): boolean { return this.savingIds.indexOf(id) >= 0; }

  private async openItem(row: TonightEntry, play: boolean): Promise<void> {
    const bound: AccountSession | null = this.boundSession;
    if (this.openingId !== 0 || !this.isSessionValid() || bound === null) { return; }
    this.openingId = row.id; this.noticeMsg = '';
    try {
      const param: DetailParams = play && row.isOnline ? { id: row.id, autoplay: true } : { id: row.id };
      await this.getUIContext().getRouter().pushUrl({ url: 'pages/DetailPage', params: param });
    } catch (_) {
      if (this.alive && Store.I.isSessionCurrent(bound)) { this.noticeMsg = '打开详情失败，请重试'; }
    } finally { if (this.alive) { this.openingId = 0; } }
  }

  private async saveToWatchLater(row: TonightEntry): Promise<void> {
    const bound: AccountSession | null = this.boundSession;
    if (this.isSaved(row) || this.isSaving(row.id) || !this.isSessionValid() || bound === null) { return; }
    this.savingIds = this.savingIds.concat([row.id]); this.noticeMsg = '';
    try {
      await addWatchLater(row.id);
      if (!this.alive || !Store.I.isSessionCurrent(bound)) { return; }
      if (this.savedIds.indexOf(row.id) < 0) { this.savedIds = this.savedIds.concat([row.id]); }
      const cached: TonightEntry | undefined = this.entryMap.get(row.id);
      if (cached !== undefined) { cached.watchLater = true; }
      this.noticeMsg = '已留到稍后观看';
    } catch (_) {
      if (this.alive && Store.I.isSessionCurrent(bound)) { this.noticeMsg = '留到以后失败，请重试'; }
    } finally { if (this.alive) { this.savingIds = this.savingIds.filter((v: number) => v !== row.id); } }
  }

  @Builder
  pillTag(text: string, color: ResourceColor) {
    Text(text).fontSize(10).fontWeight(FontWeight.Medium).fontColor(color).maxLines(1)
      .textOverflow({ overflow: TextOverflow.Ellipsis }).padding({ left: 6, right: 6, top: 2, bottom: 2 })
      .backgroundColor(Theme.BG_RAISED).borderRadius(6).margin({ right: 4, bottom: 4 })
  }

  @Builder
  controls(row: TonightEntry, single: boolean) {
    Column({ space: 6 }) {
      if (single && row.item.title.length > 0) {
        Text(row.item.title).fontSize(15).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
          .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
          .onClick(() => { this.openItem(row, false); })
      }
      Flex({ wrap: FlexWrap.Wrap }) {
        this.pillTag(row.sourceCount < 1 ? '只有资料' : (row.isOnline ? '有片源' : '暂时离线'), row.isOnline ? Theme.ACCENT : Theme.TEXT_DIM)
        if (row.runtime > 0) { this.pillTag(row.runtime < 60 ? `${row.runtime} 秒` : `${Math.round(row.runtime / 60)} 分钟`, Theme.GOLD) }
      }.width('100%')
      if (single && row.actorsText.length > 0) {
        Text(row.actorsText).fontSize(11).fontColor(Theme.TEXT_DIM).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
      }
      if (row.tagsText.length > 0) {
        Text(row.tagsText).fontSize(10).fontColor(Theme.TEXT_FAINT).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
      }
      Row({ space: 6 }) {
        Text(this.openingId === row.id ? '打开中…' : (row.isOnline ? '播放' : '看资料'))
          .fontSize(12).fontWeight(FontWeight.Medium).fontColor(row.isOnline ? Theme.ON_ACCENT : Theme.TEXT)
          .textAlign(TextAlign.Center).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1).height(36).backgroundColor(row.isOnline ? Theme.ACCENT : Theme.BG_RAISED).borderRadius(8)
          .onClick(() => { this.openItem(row, row.isOnline); })
        if (row.isOnline) {
          Text('资料').fontSize(11).fontColor(Theme.TEXT_DIM).textAlign(TextAlign.Center).maxLines(1)
            .padding({ left: 8, right: 8 }).height(36).backgroundColor(Theme.BG_RAISED).borderRadius(8)
            .onClick(() => { this.openItem(row, false); })
        }
      }.width('100%')
      Row({ space: 6 }) {
        Text(this.isSaved(row) ? '已在稍后' : (this.isSaving(row.id) ? '保存中…' : '留到以后'))
          .fontSize(11).fontColor(this.isSaved(row) ? Theme.TEXT_FAINT : Theme.TEXT)
          .textAlign(TextAlign.Center).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1).height(36).backgroundColor(Theme.BG_RAISED).borderRadius(8)
          .onClick(() => { this.saveToWatchLater(row); })
        Text('移出').fontSize(11).fontColor(Theme.TEXT_DIM).textAlign(TextAlign.Center).maxLines(1)
          .padding({ left: 8, right: 8 }).height(36).backgroundColor(Theme.BG_RAISED).borderRadius(8)
          .onClick(() => { this.noticeMsg = ''; Tonight.remove(row.id); })
      }.width('100%')
    }
    .width('100%')
  }

  @Builder
  cardItem(row: TonightEntry) {
    Column({ space: 7 }) {
      PosterCard({ item: row.item, fluid: true, allowTonight: false, showAvailability: false, onTap: () => { this.openItem(row, false); } })
      this.controls(row, false)
    }
    .width('100%').padding(8).backgroundColor(Theme.CARD_HI).borderRadius(12)
  }

  @Builder
  solo(row: TonightEntry) {
    Row({ space: 12 }) {
      PosterCard({ item: row.item, cardWidth: 96, showTitle: false, allowTonight: false, showAvailability: false,
        onTap: () => { this.openItem(row, false); } })
      Column() { this.controls(row, true) }.layoutWeight(1)
    }
    .width('100%').alignItems(VerticalAlign.Top)
    .padding(12).backgroundColor(Theme.CARD_HI).borderRadius(12)
  }

  build() {
    Column() {
      Row({ space: 8 }) {
        Text('今晚候选').fontSize(16).fontWeight(FontWeight.Bold).fontColor(Theme.TEXT).maxLines(1)
        Text(`${this.epoch >= 0 ? Tonight.count() : 0}/${Tonight.MAX_ITEMS}`).fontSize(12).fontColor(Theme.TEXT_DIM).maxLines(1)
        Blank()
        if (this.epoch >= 0 && Tonight.count() > 0) {
          Text('清空').fontSize(12).fontColor(Theme.TEXT_DIM).padding({ left: 8, right: 8, top: 6, bottom: 6 })
            .onClick(() => { this.noticeMsg = ''; Tonight.clear(); })
        }
        Text('关闭').fontSize(12).fontColor(Theme.TEXT_DIM).padding({ left: 8, right: 4, top: 6, bottom: 6 })
          .onClick(() => { this.onClose(); })
      }.width('100%').padding({ left: 16, right: 12, top: 10, bottom: 10 })

      if (this.epoch >= 0 && !Tonight.isEmpty()) {
        Text('只在本次浏览保留，想长期留着就点「留到以后」。')
          .fontSize(12).fontColor(Theme.TEXT_DIM).width('100%').padding({ left: 16, right: 16, bottom: 10 })
      }
      if (this.noticeMsg.length > 0 && this.epoch >= 0 && !Tonight.isEmpty()) {
        Row({ space: 8 }) {
          Text(this.noticeMsg).fontSize(12).fontColor(Theme.TEXT).layoutWeight(1).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text('知道了').fontSize(12).fontColor(Theme.ACCENT).onClick(() => { this.noticeMsg = ''; })
        }.width('100%').padding({ left: 16, right: 16, top: 6, bottom: 6 }).backgroundColor(Theme.ACCENT_SOFT)
      }
      if (this.errorMsg.length > 0 && this.rows.length > 0) {
        Row({ space: 8 }) {
          Text(this.errorMsg).fontSize(12).fontColor(Theme.GOLD).layoutWeight(1).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis })
          Text('重试').fontSize(12).fontColor(Theme.ACCENT).onClick(() => { if (!this.loading) { this.fetchCandidates(); } })
        }.width('100%').padding({ left: 16, right: 16, top: 6, bottom: 6 }).backgroundColor(Theme.CARD_HI)
      }

      if (this.epoch >= 0 && Tonight.count() === 0) {
        Column({ space: 6 }) {
          Text('还没有今晚候选').fontSize(15).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
          Text('长按影片海报，或在详情页点「加入今晚」。').fontSize(12).fontColor(Theme.TEXT_DIM).textAlign(TextAlign.Center)
        }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center).padding(24)
      } else if (this.loading && this.rows.length === 0) {
        Column({ space: 10 }) {
          LoadingProgress().width(28).height(28).color(Theme.ACCENT)
          Text('正在加载今晚候选…').fontSize(12).fontColor(Theme.TEXT_DIM)
        }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center)
      } else if (this.errorMsg.length > 0 && this.rows.length === 0) {
        Column({ space: 12 }) {
          Text(this.errorMsg).fontSize(13).fontColor(Theme.TEXT).textAlign(TextAlign.Center)
          Text('重试').fontSize(13).fontWeight(FontWeight.Medium).fontColor(Theme.ON_ACCENT)
            .padding({ left: 20, right: 20, top: 8, bottom: 8 }).backgroundColor(Theme.ACCENT).borderRadius(10)
            .onClick(() => { this.fetchCandidates(); })
        }.width('100%').layoutWeight(1).justifyContent(FlexAlign.Center).padding(24)
      } else if (this.rows.length === 1) {
        Scroll() {
          Column() {
            ForEach(this.rows, (row: TonightEntry) => {
              this.solo(row)
            }, (row: TonightEntry) => `${row.id}/${row.sourceCount}/${row.isOnline}/${row.watchLater}`)
          }.width('100%')
        }
        .align(Alignment.Top).padding({ left: 12, right: 12, top: 8, bottom: Theme.pageBottomSafe() })
        .width('100%').layoutWeight(1)
      } else {
        Grid() {
          ForEach(this.rows, (row: TonightEntry) => {
            GridItem() { this.cardItem(row) }
          }, (row: TonightEntry) => `${row.id}/${row.sourceCount}/${row.isOnline}/${row.watchLater}`)
        }
        .columnsTemplate('1fr 1fr').columnsGap(10).rowsGap(12)
        .padding({ left: 12, right: 12, top: 8, bottom: Theme.pageBottomSafe() }).width('100%').layoutWeight(1)
      }
    }
    .width('100%').height('100%').backgroundColor(Theme.BG_RAISED)
  }
}
