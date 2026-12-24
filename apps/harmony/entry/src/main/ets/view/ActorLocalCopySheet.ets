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
      const parsed: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const targetsArr: Object[] = Array.isArray(parsed['targets']) ? (parsed['targets'] as Object[]) : [];
      let defTargetKey: string = '';
      let defTargetName: string = typeof parsed['target_library_name'] === 'string' ? (parsed['target_library_name'] as string) : '';
      if (targetsArr.length > 0 && typeof targetsArr[0] === 'object' && targetsArr[0] !== null) {
        const t0: Record<string, Object> = targetsArr[0] as Record<string, Object>;
        defTargetKey = typeof t0['key'] === 'string' ? (t0['key'] as string) : '';
        if (typeof t0['name'] === 'string' && (t0['name'] as string).length > 0) {
          defTargetName = t0['name'] as string;
        } else if (defTargetKey.length > 0 && defTargetName.length === 0) {
          defTargetName = defTargetKey;
        }
      }
      const rawItems: Object[] = Array.isArray(parsed['items']) ? (parsed['items'] as Object[]) : [];
      const flattened: BatchPlanItem[] = [];
      const defSel: number[] = [];
      for (let i = 0; i < rawItems.length; i++) {
        if (typeof rawItems[i] !== 'object' || rawItems[i] === null) { continue; }
        const itObj: Record<string, Object> = rawItems[i] as Record<string, Object>;
        const itemId: number = typeof itObj['item_id'] === 'number'
          ? (itObj['item_id'] as number)
          : (typeof itObj['id'] === 'number' ? (itObj['id'] as number) : 0);
        const numStr: string = typeof itObj['number'] === 'string'
          ? (itObj['number'] as string)
          : (typeof itObj['canonical_key'] === 'string' ? (itObj['canonical_key'] as string) : '');
        const titleStr: string = typeof itObj['title'] === 'string' ? (itObj['title'] as string) : '';
        const sourcesArr: Object[] = Array.isArray(itObj['sources']) ? (itObj['sources'] as Object[]) : [];
        if (sourcesArr.length > 0) {
          let pickedOne: boolean = false;
          for (let j = 0; j < sourcesArr.length; j++) {
            if (typeof sourcesArr[j] !== 'object' || sourcesArr[j] === null) { continue; }
            const sm: Record<string, Object> = sourcesArr[j] as Record<string, Object>;
            const sid: number = typeof sm['source_id'] === 'number' ? (sm['source_id'] as number) : 0;
            const tkeys: Object[] = Array.isArray(sm['target_keys']) ? (sm['target_keys'] as Object[]) : [];
            let tkey: string = typeof sm['target_library_key'] === 'string' ? (sm['target_library_key'] as string) : defTargetKey;
            if (tkeys.length > 0) {
              let hasDef: boolean = false;
              let firstKey: string = '';
              for (let k = 0; k < tkeys.length; k++) {
                const tk: string = typeof tkeys[k] === 'string' ? (tkeys[k] as string) : '';
                if (tk.length > 0) {
                  if (firstKey.length === 0) { firstKey = tk; }
                  if (tk === defTargetKey) { hasDef = true; }
                }
              }
              if (hasDef) { tkey = defTargetKey; } else if (firstKey.length > 0) { tkey = firstKey; }
            }
            const row: BatchPlanItem = {
              source_id: sid,
              item_id: itemId,
              number: numStr,
              title: titleStr,
              file_size: typeof sm['file_size'] === 'number' ? (sm['file_size'] as number) : 0,
              choice: typeof sm['choice'] === 'string' ? (sm['choice'] as string) : '',
              target_library_key: tkey,
              selectable: sm['selectable'] !== false && itObj['selectable'] !== false
            };
            flattened.push(row);
            if (!pickedOne && this.canSelect(row)) {
              defSel.push(row.source_id);
              pickedOne = true;
            }
          }
        } else {
          const fallbackRow: BatchPlanItem = rawItems[i] as BatchPlanItem;
          if (!fallbackRow.target_library_key && defTargetKey.length > 0) {
            fallbackRow.target_library_key = defTargetKey;
          }
          flattened.push(fallbackRow);
          if (this.canSelect(fallbackRow)) {
            defSel.push(fallbackRow.source_id);
          }
        }
      }
      this.items = flattened;
      this.targetLibName = defTargetName;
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
      const parsed: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
      const submitted: number = typeof parsed['submitted'] === 'number'
        ? (parsed['submitted'] as number)
        : (Array.isArray(parsed['accepted'])
          ? (parsed['accepted'] as Object[]).length
          : (typeof parsed['queued'] === 'number' ? (parsed['queued'] as number) : 0));
      const existing: number = typeof parsed['existing'] === 'number' ? (parsed['existing'] as number) : 0;
      const rej: number = Array.isArray(parsed['rejected'])
        ? (parsed['rejected'] as Object[]).length
        : (typeof parsed['rejected'] === 'number' ? (parsed['rejected'] as number) : 0);
      if (submitted === 0 && existing === 0 && rej > 0) {
        this.errorText = `本次提交全部未通过（拒绝 ${rej} 项），请检查目标片库与片源状态`;
        this.resultText = '';
      } else {
        const parts: string[] = [`新增 ${submitted} 项`];
        if (existing > 0) { parts.push(`已在队列 ${existing} 项`); }
        if (rej > 0) { parts.push(`跳过/拒绝 ${rej} 项`); }
        this.resultText = `提交完成：${parts.join(' · ')}`;
      }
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
