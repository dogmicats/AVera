import { router } from '@kit.ArkUI';
import { BusinessError } from '@kit.BasicServicesKit';
import { httpGet, httpPost } from '../../common/Http';
import { Store } from '../../common/Store';
import { Theme } from '../../common/Theme';
import { AppConfig } from '../../common/AppConfig';
import { ChipOption } from '../../common/BrowseOptions';
import { sizeText } from '../../common/Util';

/**
 * 私有扩展 favorite_ingest（self 通道专属）：
 *   1. 网盘破解媒体库的滑卡整理（左滑入库 / 右滑暂跳过 / 撤回）与状态筛选；
 *   2. 批量触发入库（演员页一键预览入库 + 媒体库多选批量入库 / 跳过 / 删除）；
 *   3. 删除影片文件与元数据（复刻 local_delete 路径护栏 + 多库本地副本默认保护）。
 *
 * 按服务端 /api/v1/capabilities 动态启用。
 */

export const INGEST_STATE_OPTIONS: ChipOption[] = [
  { key: '', label: '全部' },
  { key: 'undecided', label: '未决定' },
  { key: 'ingested', label: '已入库' },
  { key: 'skipped', label: '已跳过' }
];

export interface TriageConfigResult {
  enabled: boolean;
  triage_libs: number[];
}

export interface TriageActionResult {
  ok: boolean;
  action: string;
  result?: string;
  queued?: number;
  canceled?: number;
}

export interface ActorIngestSummary {
  actor_id: number;
  actor_name: string;
  library_id: number;
  library_name: string;
  total: number;
  eligible: number;
  skipped: number;
  already: number;
  total_size: number;
}

export interface BatchPreviewItem {
  id: number;
  number: string;
  title: string;
  poster: string;
  size: number;
  /** 'undecided' | 'skipped' | 'pending' | 'running' | 'done' | 'failed' | 'in_dst' */
  status: string;
}

export interface BatchPreviewResult {
  ok: boolean;
  title: string;
  library_id: number;
  total: number;
  eligible_count: number;
  skipped_count: number;
  already_count: number;
  eligible_size: number;
  total_size: number;
  items: BatchPreviewItem[];
}

export interface BatchExecResult {
  ok: boolean;
  action: string;
  requested: number;
  queued: number;
  already: number;
  ineligible: number;
  skipped: number;
  canceled: number;
}

export interface PurgeFileEntry {
  file_id: number;
  path: string;
  name: string;
  size: number;
  library: string;
  library_id: number;
  folder: string;
  folder_host: string;
  folder_files: number;
  folder_size: number;
  exists: boolean;
  kind: string;
  file_blocked: string;
  folder_blocked: string;
  can_delete: boolean;
}

export interface PurgePlan {
  ok: boolean;
  reason?: string;
  id: number;
  number: string;
  title: string;
  has_local_copy: boolean;
  has_other_copy: boolean;
  cloud_files: PurgeFileEntry[];
  local_files: PurgeFileEntry[];
  cloud_size: number;
  local_size: number;
  total_size: number;
  can_delete_cloud: boolean;
  can_purge_all: boolean;
  default_will_delete_metadata: boolean;
}

export interface PurgeExecResult {
  ok: boolean;
  id: number;
  number: string;
  freed: number;
  remaining_files: number;
  metadata_deleted: boolean;
  meta_error?: string;
}

export interface PurgeBatchResult {
  ok: boolean;
  requested: number;
  purged: number;
  cloud_only: number;
  skipped_local: string[];
  freed: number;
}

export class IngestTriageApi {
  private static libsLoaded: boolean = false;
  private static triageLibs: number[] = [1];
  private static loadedSession: string = '';
  private static inFlight: Promise<number[]> | null = null;
  private static inFlightSession: string = '';
  private static inFlightSeq: number = 0;
  private static sessionKey(): string { return `${Store.I.captureSession().accountEpoch}|${Store.I.user}`; }
  private static activeLibs(key: string): number[] { return IngestTriageApi.libsLoaded && IngestTriageApi.loadedSession === key ? IngestTriageApi.triageLibs : [1]; }

  static async loadTriageLibs(): Promise<number[]> {
    if (!AppConfig.ENABLE_INGEST) {
      return [];
    }
    const key: string = IngestTriageApi.sessionKey();
    if (IngestTriageApi.libsLoaded && IngestTriageApi.loadedSession === key) {
      return IngestTriageApi.triageLibs.slice();
    }
    if (IngestTriageApi.inFlight !== null && IngestTriageApi.inFlightSession === key) {
      return (await IngestTriageApi.inFlight).slice();
    }
    const seq: number = ++IngestTriageApi.inFlightSeq;
    IngestTriageApi.inFlightSession = key;
    const task: Promise<number[]> = IngestTriageApi.fetchTriageLibs(key, seq);
    if (IngestTriageApi.inFlightSeq === seq && IngestTriageApi.inFlightSession === key) {
      IngestTriageApi.inFlight = task;
    }
    return (await task).slice();
  }
  private static async fetchTriageLibs(key: string, seq: number): Promise<number[]> {
    try {
      const text: string = await httpGet(`${Store.I.user}/api/user/ingest/triage/config`, Store.I.token);
      const parsed: TriageConfigResult = JSON.parse(text) as TriageConfigResult;
      if (IngestTriageApi.inFlightSeq === seq && IngestTriageApi.sessionKey() === key && parsed.enabled && parsed.triage_libs !== undefined && parsed.triage_libs.length > 0) {
        IngestTriageApi.loadedSession = key;
        IngestTriageApi.triageLibs = parsed.triage_libs.slice();
        IngestTriageApi.libsLoaded = true;
      }
    } catch (_err) {
      // 老服务端无配置接口时默认沿用网盘破解库 1
    } finally {
      if (IngestTriageApi.inFlightSeq === seq) {
        IngestTriageApi.inFlight = null;
        IngestTriageApi.inFlightSession = '';
      }
    }
    return IngestTriageApi.sessionKey() === key ? IngestTriageApi.activeLibs(key).slice() : [];
  }

  static isTriageLib(libIds: number[]): boolean {
    if (!AppConfig.ENABLE_INGEST || libIds.length !== 1) {
      return false;
    }
    return IngestTriageApi.activeLibs(IngestTriageApi.sessionKey()).indexOf(libIds[0]) >= 0;
  }

  static primaryTriageLib(): number {
    return IngestTriageApi.activeLibs(IngestTriageApi.sessionKey())[0];
  }

  static async triage(metaId: number, action: string): Promise<TriageActionResult> {
    const body: string = JSON.stringify({ metadata_id: metaId, action: action });
    const text: string = await httpPost(`${Store.I.user}/api/user/ingest/triage`, Store.I.token, body);
    return JSON.parse(text) as TriageActionResult;
  }

  static async actorSummary(actorId: number): Promise<ActorIngestSummary | null> {
    if (!AppConfig.ENABLE_INGEST || actorId <= 0) {
      return null;
    }
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/ingest/actor/${actorId}/summary`, Store.I.token);
      return JSON.parse(text) as ActorIngestSummary;
    } catch (_err) {
      return null;
    }
  }

  static async batchPreviewByActor(actorId: number, libraryId: number): Promise<BatchPreviewResult> {
    const body: string = JSON.stringify({ actor_id: actorId, library_id: libraryId });
    const text: string = await httpPost(
      `${Store.I.user}/api/user/ingest/batch/preview`, Store.I.token, body);
    return JSON.parse(text) as BatchPreviewResult;
  }

  static async batchPreviewByFilter(filterQuery: string, libraryId: number): Promise<BatchPreviewResult> {
    const body: string = JSON.stringify({ filter_query: filterQuery, library_id: libraryId });
    const text: string = await httpPost(
      `${Store.I.user}/api/user/ingest/batch/preview`, Store.I.token, body);
    return JSON.parse(text) as BatchPreviewResult;
  }

  static async batchExecute(action: string, ids: number[]): Promise<BatchExecResult> {
    const body: string = JSON.stringify({ action: action, metadata_ids: ids });
    const text: string = await httpPost(`${Store.I.user}/api/user/ingest/batch`, Store.I.token, body);
    return JSON.parse(text) as BatchExecResult;
  }

  static async purgePreview(metaId: number): Promise<PurgePlan> {
    const text: string = await httpGet(`${Store.I.user}/api/user/ingest/purge/${metaId}`, Store.I.token);
    return JSON.parse(text) as PurgePlan;
  }

  static async purgeExecute(metaId: number, includeLocal: boolean): Promise<PurgeExecResult> {
    const body: string = JSON.stringify({ confirm: true, include_local: includeLocal });
    const text: string = await httpPost(
      `${Store.I.user}/api/user/ingest/purge/${metaId}`, Store.I.token, body, 60000);
    return JSON.parse(text) as PurgeExecResult;
  }

  static async purgeBatch(ids: number[], includeLocal: boolean): Promise<PurgeBatchResult> {
    const body: string = JSON.stringify({
      confirm: true,
      metadata_ids: ids,
      include_local: includeLocal
    });
    const text: string = await httpPost(
      `${Store.I.user}/api/user/ingest/purge/batch`, Store.I.token, body, 120000);
    return JSON.parse(text) as PurgeBatchResult;
  }
}

function batchStatusLabel(status: string): string {
  if (status === 'undecided') {
    return '未决定';
  }
  if (status === 'skipped') {
    return '已跳过';
  }
  if (status === 'pending') {
    return '排队中';
  }
  if (status === 'running') {
    return '搬运中';
  }
  if (status === 'done' || status === 'in_dst') {
    return '已入库';
  }
  if (status === 'failed') {
    return '曾失败';
  }
  return status;
}

function batchStatusColor(status: string): string {
  if (status === 'done' || status === 'in_dst') {
    return '#4ADE80';
  }
  if (status === 'pending' || status === 'running') {
    return '#60A5FA';
  }
  if (status === 'failed') {
    return '#FF8FA0';
  }
  if (status === 'skipped') {
    return '#A3A3B2';
  }
  return Theme.ACCENT_INK;
}

/**
 * 单部影片安全删除确认抽屉（文件 + 元数据）。
 *
 * 多库保护：若影片在本地库也有副本，默认仅删网盘副本（保留本地与元数据）；
 * 勾选「连本地副本和元数据一起彻底删除」后才会执行全清。
 */
@Component
export struct PurgeConfirmSheet {
  @Prop metaId: number = 0;
  @Prop number: string = '';
  @Prop title: string = '';
  onClose: () => void = () => {};
  onDone: (metadataDeleted: boolean, freed: number) => void = () => {};

  @State loading: boolean = true;
  @State busy: boolean = false;
  @State error: string = '';
  @State plan: PurgePlan | undefined = undefined;
  @State includeLocal: boolean = false;

  aboutToAppear(): void {
    this.loadPlan();
  }

  private async loadPlan(): Promise<void> {
    this.loading = true;
    this.error = '';
    try {
      const p: PurgePlan = await IngestTriageApi.purgePreview(this.metaId);
      if (!p.ok) {
        this.error = p.reason !== undefined && p.reason.length > 0 ? p.reason : '无法获取删除预览';
      } else {
        this.plan = p;
      }
    } catch (err) {
      const e = err as BusinessError;
      this.error = `预览失败：${e.message}`;
    } finally {
      this.loading = false;
    }
  }

  private async runDelete(): Promise<void> {
    if (this.busy || this.plan === undefined) {
      return;
    }
    this.busy = true;
    this.error = '';
    try {
      const res: PurgeExecResult = await IngestTriageApi.purgeExecute(this.metaId, this.includeLocal);
      if (!res.ok) {
        this.error = '删除未成功';
        this.busy = false;
        return;
      }
      this.onDone(res.metadata_deleted, res.freed);
    } catch (err) {
      const e = err as BusinessError;
      this.error = `删除失败：${e.message}`;
      this.busy = false;
    }
  }

  private willDeleteMetadata(): boolean {
    if (this.plan === undefined) {
      return false;
    }
    if (this.plan.has_other_copy) {
      return false;
    }
    return this.includeLocal || !this.plan.has_local_copy;
  }

  private canConfirm(): boolean {
    if (this.plan === undefined || this.busy) {
      return false;
    }
    if (this.includeLocal) {
      return this.plan.can_purge_all;
    }
    if (this.plan.has_local_copy) {
      return this.plan.can_delete_cloud;
    }
    return this.plan.can_purge_all;
  }

  private actionText(): string {
    if (this.busy) {
      return '正在删除…';
    }
    if (this.willDeleteMetadata()) {
      return this.includeLocal ? '彻底删除全部文件与元数据' : '确认删除网盘文件与元数据';
    }
    return '仅删除网盘副本（保留本地）';
  }

  build() {
    Column({ space: 12 }) {
      Row({ space: 8 }) {
        SymbolGlyph($r('sys.symbol.trash'))
          .fontSize(16)
          .fontColor(['#FF7A8A'])
        Text(this.number.length > 0 ? `删除 · ${this.number}` : '删除影片与文件')
          .fontSize(16)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
          .layoutWeight(1)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
        Text('关闭')
          .fontSize(12)
          .fontColor(Theme.TEXT_FAINT)
          .padding({ left: 8, right: 4, top: 4, bottom: 4 })
          .onClick(() => {
            if (!this.busy) {
              this.onClose();
            }
          })
      }
      .width('100%')

      if (this.title.length > 0) {
        Text(this.title)
          .fontSize(12)
          .fontColor(Theme.TEXT_DIM)
          .maxLines(2)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
      }

      if (this.loading) {
        Row({ space: 8 }) {
          LoadingProgress().width(20).height(20).color(Theme.ACCENT)
          Text('正在扫描文件与校验安全范围…')
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
        }
        .width('100%')
        .padding({ top: 20, bottom: 20 })
        .justifyContent(FlexAlign.Center)
      } else if (this.error.length > 0 && this.plan === undefined) {
        Text(this.error)
          .fontSize(12.5)
          .fontColor('#FF8FA0')
          .width('100%')
          .padding({ top: 10, bottom: 10 })
      } else if (this.plan !== undefined) {
        Scroll() {
          Column({ space: 10 }) {
            // 网盘文件段
            if (this.plan.cloud_files.length > 0) {
              Column({ space: 6 }) {
                Row() {
                  Text(`网盘文件（${this.plan.cloud_files.length} 条）`)
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor('#FF9AA8')
                  Blank()
                  if (this.plan.cloud_size > 0) {
                    Text(sizeText(this.plan.cloud_size))
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                      .fontFeature('"tnum" 1')
                  }
                }
                .width('100%')

                ForEach(this.plan.cloud_files, (f: PurgeFileEntry) => {
                  Column({ space: 2 }) {
                    Text(`${f.library} · ${f.name}`)
                      .fontSize(12)
                      .fontColor(Theme.TEXT)
                      .maxLines(1)
                      .textOverflow({ overflow: TextOverflow.Ellipsis })
                      .width('100%')
                    Text(f.folder_blocked.length === 0
                      ? `整目录删除（${f.folder_files} 个文件 · 115 进网盘回收站）`
                      : (f.file_blocked.length === 0 ? `逐文件删除（${f.folder_blocked}）` : f.file_blocked))
                      .fontSize(10.5)
                      .fontColor(f.can_delete ? Theme.TEXT_FAINT : '#FF8FA0')
                      .width('100%')
                  }
                  .width('100%')
                  .padding(8)
                  .backgroundColor(Theme.BG_RAISED)
                  .borderRadius(10)
                }, (f: PurgeFileEntry) => `cf-${f.file_id}`)
              }
              .width('100%')
              .padding(10)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: '#33FF5F6E' })
              .borderRadius(14)
            }

            // 本地副本保护提示（A3 护栏）
            if (this.plan.has_local_copy) {
              Column({ space: 8 }) {
                Row({ space: 6 }) {
                  SymbolGlyph($r('sys.symbol.exclamationmark_triangle_fill'))
                    .fontSize(14)
                    .fontColor(['#FBBF24'])
                  Text(`检测到本地库还有 ${this.plan.local_files.length} 个副本（${sizeText(this.plan.local_size)}）`)
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor('#FDE68A')
                    .layoutWeight(1)
                }
                .width('100%')

                ForEach(this.plan.local_files, (f: PurgeFileEntry) => {
                  Text(`· ${f.library}：${f.name}`)
                    .fontSize(11)
                    .fontColor(Theme.TEXT_DIM)
                    .maxLines(1)
                    .textOverflow({ overflow: TextOverflow.Ellipsis })
                    .width('100%')
                }, (f: PurgeFileEntry) => `lf-${f.file_id}`)

                Row({ space: 8 }) {
                  Stack({ alignContent: Alignment.Center }) {
                    if (this.includeLocal) {
                      SymbolGlyph($r('sys.symbol.checkmark'))
                        .fontSize(11)
                        .fontColor(['#FFFFFF'])
                    }
                  }
                  .width(18)
                  .height(18)
                  .borderRadius(5)
                  .backgroundColor(this.includeLocal ? '#E11D48' : '#00000000')
                  .border({ width: 1, color: this.includeLocal ? '#FF7A8A' : '#55FFFFFF' })

                  Text('连本地副本和元数据一起彻底删除（不可撤销）')
                    .fontSize(11.5)
                    .fontColor(this.includeLocal ? '#FF9AA8' : Theme.TEXT_DIM)
                    .layoutWeight(1)
                }
                .width('100%')
                .padding({ top: 4, bottom: 2 })
                .onClick(() => {
                  if (!this.busy) {
                    this.includeLocal = !this.includeLocal;
                  }
                })
              }
              .width('100%')
              .padding(10)
              .backgroundColor('#22FBBF24')
              .border({ width: 0.75, color: '#55FBBF24' })
              .borderRadius(14)
            } else {
              Text('该片仅存在网盘记录：确认后将先删除网盘文件（进 115 回收站），再立即移除 amane 元数据与收藏/历史记录。')
                .fontSize(11.5)
                .fontColor(Theme.TEXT_DIM)
                .lineHeight(17)
                .width('100%')
            }

            if (this.error.length > 0) {
              Text(this.error)
                .fontSize(11.5)
                .fontColor('#FF8FA0')
                .width('100%')
            }
          }
          .width('100%')
        }
        .constraintSize({ maxHeight: 340 })
        .scrollBar(BarState.Off)

        Row({ space: 10 }) {
          Text('取消')
            .fontSize(13)
            .fontColor(Theme.TEXT)
            .layoutWeight(1)
            .height(44)
            .textAlign(TextAlign.Center)
            .backgroundColor(Theme.CARD_HI)
            .border({ width: 0.75, color: '#26FFFFFF' })
            .borderRadius(22)
            .onClick(() => {
              if (!this.busy) {
                this.onClose();
              }
            })

          Text(this.actionText())
            .fontSize(13)
            .fontWeight(FontWeight.Bold)
            .fontColor('#FFFFFF')
            .layoutWeight(2)
            .height(44)
            .textAlign(TextAlign.Center)
            .backgroundColor(this.canConfirm() ? '#D93B4E' : '#44D93B4E')
            .border({ width: 0.75, color: '#66FF8FA0' })
            .borderRadius(22)
            .onClick(() => {
              if (this.canConfirm()) {
                this.runDelete();
              }
            })
        }
        .width('100%')
        .padding({ top: 4 })
      }
    }
    .width('100%')
    .padding({ left: 18, right: 18, top: 16, bottom: 22 })
    .backgroundColor(Theme.BG)
    .border({ width: 0.75, color: '#26FFFFFF' })
    .borderRadius({ topLeft: 22, topRight: 22 })
  }
}

/**
 * 演员页 / 演员作品页「网盘破解全部入库」按钮 + 预览勾选抽屉（仅 self 通道）。
 */
@Component
export struct ActorIngestButton {
  @Prop actorId: number = 0;
  @Prop actorName: string = '';

  @State summary: ActorIngestSummary | undefined = undefined;
  @State showSheet: boolean = false;
  @State loading: boolean = false;
  @State busy: boolean = false;
  @State preview: BatchPreviewResult | undefined = undefined;
  @State pickedIds: number[] = [];
  @State includeSkipped: boolean = false;
  @State note: string = '';
  private loadedActor: number = 0;

  aboutToAppear(): void {
    this.loadSummary();
  }

  onDidBuild(): void {
    if (this.actorId > 0 && this.actorId !== this.loadedActor) {
      this.loadedActor = this.actorId;
      this.loadSummary();
    }
  }

  private async loadSummary(): Promise<void> {
    if (!AppConfig.ENABLE_INGEST || this.actorId <= 0) {
      return;
    }
    this.loadedActor = this.actorId;
    const res: ActorIngestSummary | null = await IngestTriageApi.actorSummary(this.actorId);
    if (res !== null) {
      this.summary = res;
    }
  }

  private async openPreview(): Promise<void> {
    if (this.summary === undefined) {
      return;
    }
    this.showSheet = true;
    this.loading = true;
    this.note = '';
    try {
      const p: BatchPreviewResult = await IngestTriageApi.batchPreviewByActor(
        this.actorId, this.summary.library_id);
      this.preview = p;
      this.syncDefaultPick(p, this.includeSkipped);
    } catch (err) {
      const e = err as BusinessError;
      this.note = `预览失败：${e.message}`;
    } finally {
      this.loading = false;
    }
  }

  private syncDefaultPick(p: BatchPreviewResult, withSkipped: boolean): void {
    const next: number[] = [];
    for (let i = 0; i < p.items.length; i++) {
      const st: string = p.items[i].status;
      if (st === 'undecided' || st === 'failed' || (withSkipped && st === 'skipped')) {
        next.push(p.items[i].id);
      }
    }
    this.pickedIds = next;
  }

  private isPicked(id: number): boolean {
    return this.pickedIds.indexOf(id) >= 0;
  }

  private togglePick(id: number): void {
    const idx: number = this.pickedIds.indexOf(id);
    const next: number[] = this.pickedIds.slice();
    if (idx >= 0) {
      next.splice(idx, 1);
    } else {
      next.push(id);
    }
    this.pickedIds = next;
  }

  private pickedBytes(): number {
    if (this.preview === undefined) {
      return 0;
    }
    let sum: number = 0;
    for (let i = 0; i < this.preview.items.length; i++) {
      if (this.pickedIds.indexOf(this.preview.items[i].id) >= 0) {
        sum += this.preview.items[i].size;
      }
    }
    return sum;
  }

  private async submitBatch(): Promise<void> {
    if (this.busy || this.pickedIds.length === 0) {
      return;
    }
    this.busy = true;
    this.note = '正在加入入库队列…';
    try {
      const res: BatchExecResult = await IngestTriageApi.batchExecute('ingest', this.pickedIds);
      this.note = `已加入队列 ${res.queued} 部${res.already > 0 ? `（${res.already} 部已在库/队列中）` : ''}`;
      await this.loadSummary();
      if (this.summary !== undefined) {
        const p: BatchPreviewResult = await IngestTriageApi.batchPreviewByActor(
          this.actorId, this.summary.library_id);
        this.preview = p;
        this.syncDefaultPick(p, this.includeSkipped);
      }
    } catch (err) {
      const e = err as BusinessError;
      this.note = `提交失败：${e.message}`;
    } finally {
      this.busy = false;
    }
  }

  private pillLabel(): string {
    if (this.summary === undefined) {
      return '';
    }
    if (this.summary.eligible > 0) {
      return `入库破解 ${this.summary.eligible}`;
    }
    if (this.summary.skipped > 0) {
      return `破解 ${this.summary.total}`;
    }
    return `已入库 ${this.summary.total}`;
  }

  @Builder
  PreviewSheet() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        Text(this.preview !== undefined ? this.preview.title : `${this.actorName} · 网盘破解`)
          .fontSize(16)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
          .layoutWeight(1)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
        Text('入库管理 ›')
          .fontSize(11.5)
          .fontColor(Theme.ACCENT_INK)
          .onClick(() => {
            this.showSheet = false;
            router.pushUrl({ url: 'pages/IngestManagerPage' });
          })
      }
      .width('100%')
      .padding({ left: 18, right: 18, top: 6 })

      if (this.loading) {
        Column() {
          LoadingProgress().width(24).height(24).color(Theme.ACCENT)
        }
        .width('100%')
        .layoutWeight(1)
        .justifyContent(FlexAlign.Center)
      } else if (this.preview !== undefined) {
        // 统计与快选栏
        Column({ space: 8 }) {
          Text(`共 ${this.preview.total} 部 · 待入库 ${this.preview.eligible_count} · 已跳过 ${this.preview.skipped_count} · 已入库/排队 ${this.preview.already_count}`)
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')

          Row({ space: 8 }) {
            if (this.preview.skipped_count > 0) {
              Text(this.includeSkipped ? `✓ 含已跳过(${this.preview.skipped_count})` : `包含已跳过(${this.preview.skipped_count})`)
                .fontSize(11)
                .fontColor(this.includeSkipped ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                .backgroundColor(this.includeSkipped ? Theme.accentAlpha(0.18) : Theme.CARD_HI)
                .border({ width: 0.75, color: this.includeSkipped ? Theme.inkAlpha(0.45) : '#22FFFFFF' })
                .borderRadius(12)
                .onClick(() => {
                  this.includeSkipped = !this.includeSkipped;
                  if (this.preview !== undefined) {
                    this.syncDefaultPick(this.preview, this.includeSkipped);
                  }
                })
            }
            Text('全选未入库')
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .backgroundColor(Theme.CARD_HI)
              .borderRadius(12)
              .onClick(() => {
                if (this.preview !== undefined) {
                  this.syncDefaultPick(this.preview, true);
                }
              })
            Text('清空')
              .fontSize(11)
              .fontColor(Theme.TEXT_FAINT)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .backgroundColor(Theme.CARD_HI)
              .borderRadius(12)
              .onClick(() => {
                this.pickedIds = [];
              })
          }
          .width('100%')
        }
        .width('100%')
        .padding({ left: 18, right: 18 })

        if (this.note.length > 0) {
          Text(this.note)
            .fontSize(11.5)
            .fontColor(Theme.ACCENT_INK)
            .width('100%')
            .padding({ left: 18, right: 18 })
        }

        List({ space: 6 }) {
          ForEach(this.preview.items, (it: BatchPreviewItem) => {
            ListItem() {
              Row({ space: 10 }) {
                Stack({ alignContent: Alignment.Center }) {
                  if (this.isPicked(it.id)) {
                    SymbolGlyph($r('sys.symbol.checkmark'))
                      .fontSize(11)
                      .fontColor([Theme.ON_ACCENT])
                  }
                }
                .width(20)
                .height(20)
                .borderRadius(6)
                .backgroundColor(this.isPicked(it.id) ? Theme.ACCENT : '#00000000')
                .border({ width: 1, color: this.isPicked(it.id) ? Theme.ACCENT : '#44FFFFFF' })

                Column({ space: 2 }) {
                  Row({ space: 6 }) {
                    Text(it.number.length > 0 ? it.number : `#${it.id}`)
                      .fontSize(12.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.TEXT)
                    if (it.size > 0) {
                      Text(sizeText(it.size))
                        .fontSize(10.5)
                        .fontColor(Theme.TEXT_FAINT)
                        .fontFeature('"tnum" 1')
                    }
                    Blank()
                    Text(batchStatusLabel(it.status))
                      .fontSize(10)
                      .fontColor(batchStatusColor(it.status))
                  }
                  .width('100%')
                  if (it.title.length > 0) {
                    Text(it.title)
                      .fontSize(11)
                      .fontColor(Theme.TEXT_DIM)
                      .maxLines(1)
                      .textOverflow({ overflow: TextOverflow.Ellipsis })
                      .width('100%')
                  }
                }
                .layoutWeight(1)
                .alignItems(HorizontalAlign.Start)
              }
              .width('100%')
              .padding({ left: 10, right: 10, top: 8, bottom: 8 })
              .backgroundColor(this.isPicked(it.id) ? Theme.accentAlpha(0.14) : Theme.CARD)
              .border({ width: 0.75, color: this.isPicked(it.id) ? Theme.accentAlpha(0.45) : '#18FFFFFF' })
              .borderRadius(12)
              .onClick(() => {
                this.togglePick(it.id);
              })
            }
          }, (it: BatchPreviewItem) => `bi-${it.id}-${it.status}-${this.isPicked(it.id) ? 1 : 0}`)
        }
        .width('100%')
        .layoutWeight(1)
        .padding({ left: 16, right: 16 })
        .scrollBar(BarState.Off)

        Row({ space: 10 }) {
          Text(this.busy
            ? '正在提交…'
            : (this.pickedIds.length > 0
              ? `全部加入入库队列（${this.pickedIds.length} 部 · ${sizeText(this.pickedBytes())}）`
              : '请先勾选要入库的影片'))
            .fontSize(13.5)
            .fontWeight(FontWeight.Bold)
            .fontColor(this.pickedIds.length > 0 ? Theme.ON_ACCENT : Theme.TEXT_FAINT)
            .width('100%')
            .height(46)
            .textAlign(TextAlign.Center)
            .linearGradient(this.pickedIds.length > 0 ? Theme.ctaGradient() : {
              angle: 90,
              colors: [[Theme.CARD_HI, 0], [Theme.CARD_HI, 1]]
            })
            .borderRadius(23)
            .onClick(() => {
              this.submitBatch();
            })
        }
        .width('100%')
        .padding({ left: 16, right: 16, top: 4, bottom: 18 })
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }

  build() {
    if (AppConfig.ENABLE_INGEST && this.summary !== undefined && this.summary.total > 0) {
      Row({ space: 4 }) {
        SymbolGlyph($r('sys.symbol.download'))
          .fontSize(11)
          .fontColor([this.summary.eligible > 0 ? Theme.ACCENT_INK : '#6EE7B7'])
        Text(this.pillLabel())
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor(this.summary.eligible > 0 ? Theme.ACCENT_INK : '#6EE7B7')
      }
      .padding({ left: 10, right: 10, top: 5, bottom: 5 })
      .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
      .backgroundColor(this.summary.eligible > 0 ? Theme.accentAlpha(0.20) : '#224ADE80')
      .border({ width: 0.75, color: this.summary.eligible > 0 ? Theme.inkAlpha(0.50) : '#4D4ADE80' })
      .borderRadius(11)
      .onClick(() => {
        this.openPreview();
      })
      .bindSheet($$this.showSheet, this.PreviewSheet(), {
        height: SheetSize.LARGE,
        dragBar: true,
        backgroundColor: Theme.BG,
        blurStyle: BlurStyle.COMPONENT_ULTRA_THICK
      })
    }
  }
}

/**
 * 媒体库多选批量操作栏（网盘破解库 self 专属）：
 *   支持 批量入库 / 批量跳过 / 批量删除 + 全选当前筛选（最多 500 部）。
 */
@Component
export struct BrowseBatchBar {
  @Prop selectedIds: number[] = [];
  @Prop loadedCount: number = 0;
  @Prop totalCount: number = 0;
  @Prop libraryId: number = 1;
  @Prop filterQuery: string = '';
  @Prop tabInset: number = 0;
  onSelectAllLoaded: () => void = () => {};
  onClear: () => void = () => {};
  onExit: () => void = () => {};
  onDone: (msg: string) => void = () => {};

  @State busy: boolean = false;
  @State showDeleteConfirm: boolean = false;
  @State showFilterPreview: boolean = false;
  @State filterLoading: boolean = false;
  @State filterPreview: BatchPreviewResult | undefined = undefined;
  @State filterPickedIds: number[] = [];
  @State note: string = '';

  private async runBatch(action: string, ids: number[]): Promise<void> {
    if (this.busy || ids.length === 0) {
      return;
    }
    this.busy = true;
    try {
      const res: BatchExecResult = await IngestTriageApi.batchExecute(action, ids);
      if (action === 'ingest') {
        this.onDone(`已加入入库队列 ${res.queued} 部${res.already > 0 ? `（${res.already} 部已在库/队列）` : ''}`);
      } else {
        this.onDone(`已标记跳过 ${res.skipped} 部`);
      }
    } catch (err) {
      const e = err as BusinessError;
      this.note = `操作失败：${e.message}`;
    } finally {
      this.busy = false;
    }
  }

  private async runBatchDelete(): Promise<void> {
    if (this.busy || this.selectedIds.length === 0) {
      return;
    }
    this.busy = true;
    try {
      const res: PurgeBatchResult = await IngestTriageApi.purgeBatch(this.selectedIds, false);
      this.showDeleteConfirm = false;
      const parts: string[] = [];
      if (res.purged > 0) {
        parts.push(`已删除 ${res.purged} 部`);
      }
      if (res.skipped_local.length > 0) {
        parts.push(`跳过 ${res.skipped_local.length} 部（含本地副本）`);
      }
      if (res.freed > 0) {
        parts.push(`释放 ${sizeText(res.freed)}`);
      }
      this.onDone(parts.length > 0 ? parts.join(' · ') : '没有可删除的网盘条目');
    } catch (err) {
      const e = err as BusinessError;
      this.note = `批量删除失败：${e.message}`;
    } finally {
      this.busy = false;
    }
  }

  private async openFilterAllIngest(): Promise<void> {
    this.showFilterPreview = true;
    this.filterLoading = true;
    this.note = '';
    try {
      const p: BatchPreviewResult = await IngestTriageApi.batchPreviewByFilter(
        this.filterQuery, this.libraryId);
      this.filterPreview = p;
      const next: number[] = [];
      for (let i = 0; i < p.items.length; i++) {
        const st: string = p.items[i].status;
        if (st === 'undecided' || st === 'failed') {
          next.push(p.items[i].id);
        }
      }
      this.filterPickedIds = next;
    } catch (err) {
      const e = err as BusinessError;
      this.note = `拉取筛选列表失败：${e.message}`;
    } finally {
      this.filterLoading = false;
    }
  }

  @Builder
  FilterBatchSheet() {
    Column({ space: 10 }) {
      Text('按当前筛选结果批量入库')
        .fontSize(16)
        .fontWeight(FontWeight.Bold)
        .fontColor(Theme.TEXT)
        .width('100%')
        .padding({ left: 18, right: 18, top: 8 })

      if (this.filterLoading) {
        Column() {
          LoadingProgress().width(24).height(24).color(Theme.ACCENT)
        }
        .width('100%')
        .height(180)
        .justifyContent(FlexAlign.Center)
      } else if (this.filterPreview !== undefined) {
        Text(`命中 ${this.filterPreview.total} 部（上限 500）· 待入库 ${this.filterPreview.eligible_count} 部 · 预计 ${sizeText(this.filterPreview.eligible_size)}`)
          .fontSize(12)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
          .padding({ left: 18, right: 18 })

        Text('只会把未入库/曾失败的影片加入后台搬运队列，已在库或已跳过的条目自动跳过；搬运仍按 NAS 磁盘水位护栏逐条执行。')
          .fontSize(11)
          .fontColor(Theme.TEXT_FAINT)
          .lineHeight(17)
          .width('100%')
          .padding({ left: 18, right: 18 })

        Row({ space: 10 }) {
          Text('取消')
            .fontSize(13)
            .fontColor(Theme.TEXT)
            .layoutWeight(1)
            .height(44)
            .textAlign(TextAlign.Center)
            .backgroundColor(Theme.CARD_HI)
            .borderRadius(22)
            .onClick(() => {
              this.showFilterPreview = false;
            })
          Text(this.busy ? '提交中…' : `确认入库 ${this.filterPickedIds.length} 部`)
            .fontSize(13)
            .fontWeight(FontWeight.Bold)
            .fontColor(this.filterPickedIds.length > 0 ? Theme.ON_ACCENT : Theme.TEXT_FAINT)
            .layoutWeight(2)
            .height(44)
            .textAlign(TextAlign.Center)
            .linearGradient(this.filterPickedIds.length > 0 ? Theme.ctaGradient() : {
              angle: 90,
              colors: [[Theme.CARD_HI, 0], [Theme.CARD_HI, 1]]
            })
            .borderRadius(22)
            .onClick(() => {
              if (this.filterPickedIds.length > 0) {
                this.showFilterPreview = false;
                this.runBatch('ingest', this.filterPickedIds);
              }
            })
        }
        .width('100%')
        .padding({ left: 16, right: 16, top: 8, bottom: 16 })
      }
    }
    .width('100%')
    .backgroundColor(Theme.BG)
  }

  build() {
    Column({ space: 8 }) {
      if (this.showDeleteConfirm) {
        Column({ space: 8 }) {
          Text(`确认批量删除已选 ${this.selectedIds.length} 部网盘影片与元数据？`)
            .fontSize(13)
            .fontWeight(FontWeight.Bold)
            .fontColor('#FF9AA8')
            .width('100%')
          Text('将删除网盘文件（进 115 回收站）并移除对应元数据；在本地库已有副本的影片会自动跳过不删。')
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
            .lineHeight(16)
            .width('100%')
          Row({ space: 10 }) {
            Text('先不删')
              .fontSize(12)
              .fontColor(Theme.TEXT)
              .layoutWeight(1)
              .height(36)
              .textAlign(TextAlign.Center)
              .backgroundColor(Theme.CARD_HI)
              .borderRadius(18)
              .onClick(() => {
                this.showDeleteConfirm = false;
              })
            Text(this.busy ? '删除中…' : '确认批量删除')
              .fontSize(12)
              .fontWeight(FontWeight.Bold)
              .fontColor('#FFFFFF')
              .layoutWeight(1)
              .height(36)
              .textAlign(TextAlign.Center)
              .backgroundColor('#D93B4E')
              .borderRadius(18)
              .onClick(() => {
                this.runBatchDelete();
              })
          }
          .width('100%')
        }
        .width('100%')
        .padding(12)
        .backgroundColor('#E61A1014')
        .border({ width: 0.75, color: '#66FF5F6E' })
        .borderRadius(14)
      }

      Row({ space: 8 }) {
        Text(`已选 ${this.selectedIds.length} 部`)
          .fontSize(12.5)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
          .fontFeature('"tnum" 1')
        Text(this.selectedIds.length >= this.loadedCount && this.loadedCount > 0 ? '取消全选' : '全选已载')
          .fontSize(11)
          .fontColor(Theme.ACCENT_INK)
          .padding({ left: 8, right: 8, top: 4, bottom: 4 })
          .backgroundColor(Theme.accentAlpha(0.16))
          .borderRadius(10)
          .onClick(() => {
            if (this.selectedIds.length >= this.loadedCount && this.loadedCount > 0) {
              this.onClear();
            } else {
              this.onSelectAllLoaded();
            }
          })
        if (this.totalCount > 0) {
          Text(`全选筛选(${Math.min(this.totalCount, 500)})`)
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
            .padding({ left: 8, right: 8, top: 4, bottom: 4 })
            .backgroundColor(Theme.CARD_HI)
            .borderRadius(10)
            .onClick(() => {
              this.openFilterAllIngest();
            })
        }
        Blank()
        Text('退出')
          .fontSize(11.5)
          .fontColor(Theme.TEXT_FAINT)
          .padding({ left: 6, right: 2, top: 4, bottom: 4 })
          .onClick(() => {
            this.onExit();
          })
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      if (this.note.length > 0) {
        Text(this.note)
          .fontSize(10.5)
          .fontColor('#FF8FA0')
          .width('100%')
      }

      Row({ space: 8 }) {
        Text(this.busy ? '处理中…' : '批量入库')
          .fontSize(12.5)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.selectedIds.length > 0 ? Theme.ON_ACCENT : Theme.TEXT_FAINT)
          .layoutWeight(1.3)
          .height(38)
          .textAlign(TextAlign.Center)
          .linearGradient(this.selectedIds.length > 0 ? Theme.ctaGradient() : {
            angle: 90,
            colors: [[Theme.CARD_HI, 0], [Theme.CARD_HI, 1]]
          })
          .borderRadius(19)
          .onClick(() => {
            if (this.selectedIds.length > 0) {
              this.runBatch('ingest', this.selectedIds);
            }
          })

        Text('批量跳过')
          .fontSize(12)
          .fontWeight(FontWeight.Medium)
          .fontColor(this.selectedIds.length > 0 ? Theme.TEXT : Theme.TEXT_FAINT)
          .layoutWeight(1)
          .height(38)
          .textAlign(TextAlign.Center)
          .backgroundColor(Theme.CARD_HI)
          .border({ width: 0.75, color: '#26FFFFFF' })
          .borderRadius(19)
          .onClick(() => {
            if (this.selectedIds.length > 0) {
              this.runBatch('skip', this.selectedIds);
            }
          })

        Text('批量删除')
          .fontSize(12)
          .fontWeight(FontWeight.Medium)
          .fontColor(this.selectedIds.length > 0 ? '#FF8FA0' : Theme.TEXT_FAINT)
          .layoutWeight(1)
          .height(38)
          .textAlign(TextAlign.Center)
          .backgroundColor(this.selectedIds.length > 0 ? '#24FF5F6E' : Theme.CARD_HI)
          .border({ width: 0.75, color: this.selectedIds.length > 0 ? '#59FF5F6E' : '#18FFFFFF' })
          .borderRadius(19)
          .onClick(() => {
            if (this.selectedIds.length > 0 && !this.busy) {
              this.showDeleteConfirm = true;
            }
          })
      }
      .width('100%')
    }
    .width('100%')
    .padding({ left: 14, right: 14, top: 12, bottom: 12 })
    .backgroundBlurStyle(BlurStyle.COMPONENT_ULTRA_THICK)
    .backgroundColor('#E6121218')
    .border({ width: 0.75, color: '#28FFFFFF' })
    .borderRadius(20)
    .margin({ left: 12, right: 12, bottom: this.tabInset + 10 })
    .bindSheet($$this.showFilterPreview, this.FilterBatchSheet(), {
      height: SheetSize.MEDIUM,
      dragBar: true,
      backgroundColor: Theme.BG,
      blurStyle: BlurStyle.COMPONENT_ULTRA_THICK
    })
  }
}
