import { router } from '@kit.ArkUI';
import { httpGet, httpPost } from '../common/Http';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';

interface BatchPlanItem {
  item_id: number;
  source_id: number;
  number?: string;
  title?: string;
  file_size?: number;
  status?: string;
  selectable?: boolean;
  target_library_key?: string;
  choice?: string;
  label?: string;
}

interface BatchPlanResp {
  items?: BatchPlanItem[];
  total?: number;
  target_library_name?: string;
  detail?: string;
}

interface BatchSubmitItem {
  source_id: number;
  item_id: number;
  target_library_key: string;
  choice: string;
}

interface BatchSubmitResp {
  queued?: number;
  accepted?: Object[];
  rejected?: Object[];
  detail?: string;
}

function fmtSize(bytes: number): string {
  if (bytes <= 0) { return ''; }
  const gb: number = bytes / (1024 * 1024 * 1024);
  if (gb >= 1) { return `${gb.toFixed(2)} GB`; }
  const mb: number = bytes / (1024 * 1024);
  return `${Math.max(1, Math.round(mb))} MB`;
}

/**
 * 演员页一键「网盘转存本地」批量弹窗（同步 Web ActorLocalCopyModal）：
 * - GET /api/v1/local-copies/batch?actor_id=&q=
 * - POST /api/v1/local-copies/batch
 * - 提交成功后可直达 LocalCopiesPage 查看任务进度
 */
@Component
export struct ActorLocalCopySheet {
  @Prop actorId: number = 0;
  @Prop actorName: string = '';
  onClose?: () => void;

  @State loading: boolean = true;
  @State submitting: boolean = false;
  @State errorText: string = '';
  @State resultText: string = '';
  @State items: BatchPlanItem[] = [];
  @State selectedIds: number[] = [];
  @State targetLibName: string = '';

  aboutToAppear(): void {
    this.loadPlan();
  }

  private async loadPlan(): Promise<void> {
    this.loading = true;
    this.errorText = '';
    try {
      const qs: string = this.actorId > 0
        ? `actor_id=${this.actorId}`
        : `q=${encodeURIComponent(this.actorName)}`;
      const raw: string = await httpGet(`${Store.I.user}/api/v1/local-copies/batch?${qs}`, Store.I.token);
      const res: BatchPlanResp = JSON.parse(raw) as BatchPlanResp;
      const list: BatchPlanItem[] = Array.isArray(res.items) ? res.items : [];
      this.items = list;
      this.targetLibName = res.target_library_name || '';
      const defSel: number[] = [];
      for (let i = 0; i < list.length; i++) {
        if (this.canSelect(list[i])) {
          defSel.push(list[i].source_id);
        }
      }
      this.selectedIds = defSel;
    } catch (_err) {
      this.errorText = '无法读取该演员的网盘可转存列表（需要管理员权限）';
    } finally {
      this.loading = false;
    }
  }

  private canSelect(it: BatchPlanItem): boolean {
    if (it.selectable === false) { return false; }
    return it.source_id > 0 && it.item_id > 0
      && (it.target_library_key !== undefined && it.target_library_key.length > 0)
      && (it.choice !== undefined && it.choice.length > 0);
  }

  private isSelected(sid: number): boolean {
    return this.selectedIds.indexOf(sid) >= 0;
  }

  private toggleItem(it: BatchPlanItem): void {
    if (!this.canSelect(it)) { return; }
    const idx: number = this.selectedIds.indexOf(it.source_id);
    if (idx >= 0) {
      const next: number[] = [];
      for (let i = 0; i < this.selectedIds.length; i++) {
        if (i !== idx) { next.push(this.selectedIds[i]); }
      }
      this.selectedIds = next;
    } else {
      this.selectedIds = this.selectedIds.concat([it.source_id]);
    }
  }

  private selectAll(): void {
    const out: number[] = [];
    for (let i = 0; i < this.items.length; i++) {
      if (this.canSelect(this.items[i])) { out.push(this.items[i].source_id); }
    }
    this.selectedIds = out;
  }

  private selectedBytes(): number {
    let total: number = 0;
    for (let i = 0; i < this.items.length; i++) {
      if (this.isSelected(this.items[i].source_id)) {
        total += this.items[i].file_size || 0;
      }
    }
    return total;
  }

  private async submit(): Promise<void> {
    if (this.submitting || this.selectedIds.length === 0) { return; }
    const payloadItems: BatchSubmitItem[] = [];
    for (let i = 0; i < this.items.length; i++) {
      const it: BatchPlanItem = this.items[i];
      if (this.isSelected(it.source_id) && this.canSelect(it)) {
        payloadItems.push({
          source_id: it.source_id,
          item_id: it.item_id,
          target_library_key: it.target_library_key || '',
          choice: it.choice || ''
        });
      }
    }
    if (payloadItems.length === 0) { return; }
    this.submitting = true;
    this.errorText = '';
    try {
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/local-copies/batch`,
        Store.I.token,
        JSON.stringify({ items: payloadItems })
      );
      const res: BatchSubmitResp = JSON.parse(raw) as BatchSubmitResp;
      const acc: number = Array.isArray(res.accepted) ? res.accepted.length : (res.queued || payloadItems.length);
      const rej: number = Array.isArray(res.rejected) ? res.rejected.length : 0;
      this.resultText = rej > 0
        ? `已加入 ${acc} 部到本地保存队列（${rej} 部已在队列或不符合条件）`
        : `已成功加入 ${acc} 部到本地保存队列`;
    } catch (_err) {
      this.errorText = '批量提交失败，请检查目标片库可用空间或稍后重试';
    } finally {
      this.submitting = false;
    }
  }

  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      Column()
        .width('100%')
        .height('100%')
        .backgroundColor('#99000000')
        .onClick(() => {
          if (this.onClose !== undefined) { this.onClose(); }
        })

      Column({ space: 10 }) {
        Row() {
          Column({ space: 2 }) {
            Text(`${this.actorName} · 网盘转存本地`)
              .fontSize(15.5)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
            Text(this.targetLibName.length > 0 ? `目标片库：${this.targetLibName}` : '将所选网盘片源复制到本地片库')
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
          }
          .alignItems(HorizontalAlign.Start)
          .layoutWeight(1)

          Text('管理本地保存 ›')
            .fontSize(12)
            .fontColor(Theme.ACCENT_INK)
            .margin({ right: 10 })
            .onClick(() => {
              if (this.onClose !== undefined) { this.onClose(); }
              router.pushUrl({ url: 'pages/LocalCopiesPage' });
            })
          Text('关闭')
            .fontSize(12.5)
            .fontColor(Theme.TEXT_DIM)
            .onClick(() => {
              if (this.onClose !== undefined) { this.onClose(); }
            })
        }
        .width('100%')

        if (this.loading) {
          Column() {
            LoadingProgress().width(26).height(26).color(Theme.ACCENT)
          }
          .width('100%')
          .height(140)
          .justifyContent(FlexAlign.Center)
        } else if (this.resultText.length > 0) {
          Column({ space: 10 }) {
            Text(this.resultText)
              .fontSize(13.5)
              .fontColor('#6EE7B7')
              .width('100%')
            Row({ space: 10 }) {
              Button('查看本地保存进度')
                .layoutWeight(1)
                .height(38)
                .fontSize(13)
                .fontColor(Theme.ON_ACCENT)
                .backgroundColor(Theme.ACCENT)
                .borderRadius(10)
                .onClick(() => {
                  if (this.onClose !== undefined) { this.onClose(); }
                  router.pushUrl({ url: 'pages/LocalCopiesPage' });
                })
              Button('完成')
                .height(38)
                .fontSize(13)
                .fontColor(Theme.TEXT)
                .backgroundColor(Theme.CARD)
                .borderRadius(10)
                .onClick(() => {
                  if (this.onClose !== undefined) { this.onClose(); }
                })
            }
            .width('100%')
          }
          .padding(12)
          .backgroundColor(Theme.CARD)
          .borderRadius(12)
        } else {
          Row({ space: 8 }) {
            Text('全选可选')
              .fontSize(11.5)
              .fontColor(Theme.ACCENT_INK)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .backgroundColor(Theme.accentAlpha(0.18))
              .borderRadius(10)
              .onClick(() => { this.selectAll(); })
            Text('清空')
              .fontSize(11.5)
              .fontColor(Theme.TEXT_DIM)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .backgroundColor(Theme.CARD)
              .borderRadius(10)
              .onClick(() => { this.selectedIds = []; })
            Blank()
            Text(`已选 ${this.selectedIds.length} 部${this.selectedBytes() > 0 ? ' · ' + fmtSize(this.selectedBytes()) : ''}`)
              .fontSize(11.5)
              .fontColor(Theme.TEXT_DIM)
              .fontFeature('"tnum" 1')
          }
          .width('100%')

          if (this.errorText.length > 0) {
            Text(this.errorText).fontSize(12).fontColor('#FF8FA0').width('100%')
          }

          if (this.items.length === 0) {
            Text('该演员当前没有待转存的网盘片源')
              .fontSize(12.5)
              .fontColor(Theme.TEXT_DIM)
              .padding({ top: 24, bottom: 24 })
          } else {
            Scroll() {
              Column({ space: 6 }) {
                ForEach(this.items, (it: BatchPlanItem) => {
                  Row({ space: 8 }) {
                    Text(this.isSelected(it.source_id) ? '☑' : (this.canSelect(it) ? '☐' : '—'))
                      .fontSize(15)
                      .fontColor(this.isSelected(it.source_id) ? Theme.ACCENT_INK : Theme.TEXT_FAINT)
                    Column({ space: 2 }) {
                      Text(it.number !== undefined && it.number.length > 0
                        ? `${it.number} · ${it.title || ''}` : (it.title || `条目 #${it.item_id}`))
                        .fontSize(12.5)
                        .fontColor(this.canSelect(it) ? Theme.TEXT : Theme.TEXT_FAINT)
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                      Text(it.label || (this.canSelect(it) ? '网盘可转存' : (it.status || '不可转存')))
                        .fontSize(10.5)
                        .fontColor(this.canSelect(it) ? '#9EF0C8' : Theme.TEXT_FAINT)
                    }
                    .layoutWeight(1)
                    .alignItems(HorizontalAlign.Start)

                    if ((it.file_size || 0) > 0) {
                      Text(fmtSize(it.file_size || 0))
                        .fontSize(11)
                        .fontColor(Theme.TEXT_DIM)
                        .fontFeature('"tnum" 1')
                    }
                  }
                  .width('100%')
                  .padding(10)
                  .backgroundColor(this.isSelected(it.source_id) ? Theme.accentAlpha(0.16) : Theme.CARD)
                  .borderRadius(10)
                  .onClick(() => { this.toggleItem(it); })
                }, (it: BatchPlanItem) => `alc-${it.item_id}-${it.source_id}-${this.isSelected(it.source_id) ? 1 : 0}`)
              }
              .width('100%')
            }
            .constraintSize({ maxHeight: 300 })
            .scrollBar(BarState.Off)
            .width('100%')
          }

          Button(this.submitting
            ? '正在提交…'
            : (this.selectedIds.length > 0 ? `加入本地保存（${this.selectedIds.length} 部）` : '请先勾选影片'))
            .width('100%')
            .height(42)
            .fontSize(14)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ON_ACCENT)
            .backgroundColor(this.selectedIds.length > 0 ? Theme.ACCENT : '#33FFFFFF')
            .borderRadius(12)
            .enabled(!this.submitting && this.selectedIds.length > 0)
            .onClick(() => { this.submit(); })
        }
      }
      .width('100%')
      .padding({ left: 16, right: 16, top: 16, bottom: 28 })
      .backgroundColor(Theme.BG_RAISED)
      .borderRadius({ topLeft: 20, topRight: 20 })
      .border({ width: { top: 0.75 }, color: Theme.STROKE })
      .onClick(() => {})
    }
    .width('100%')
    .height('100%')
  }
}
