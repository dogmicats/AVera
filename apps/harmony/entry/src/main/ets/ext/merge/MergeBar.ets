import { BusinessError } from '@kit.BasicServicesKit';
import { httpGet, httpPost } from '../../common/Http';
import { Store } from '../../common/Store';
import { Theme } from '../../common/Theme';
import { FacetPick, facetLabel } from '../facets/FacetTypes';
import {
  MergeApply, MergeJob, MergePreview, MergeRef,
  emptyJob, emptyPreview, safeApply, safeJob, safePreview
} from './MergeTypes';
interface ApplyRaw { ok?: boolean | null; jobId?: number | null; nfoTotal?: number | null; kind?: string | null; target?: MergeRef | null; }

/**
 * 底部悬浮胶囊（58 高 + 12 底距）之上留出的安全距离。
 * 与 FacetsTab 里 Grid 的 bottom padding 同源：那 84 是给胶囊让位的，
 * 操作条要停在胶囊上面，不能压在它底下 —— 压在下面就是「点不到」。
 */
const TAB_SAFE: number = 84;

/**
 * 私有扩展 facet_merge：标签 / 系列列表页的「多选合并」操作条。
 *
 * 三块：
 *  - 悬浮操作条：已选几项（点开看全部已选）/ 取消 / 合并…；
 *  - 「已选」面板：逐条列名字与作品数，可单个摘掉、可清空 —— 标签太多时
 *    选中的几项很可能散在列表两头，光靠列表里的描边根本数不清；
 *  - 确认层：选保留项 → 看清影响面（多少部影片、回写多少份 nfo）→ 提交 → 看进度。
 *
 * 选中项是 FacetPick（自带名字与作品数）而不是裸 id：换过搜索词之后当前列表里
 * 已经没有它了，只有 id 就还原不出名字，也就算不出合计。
 *
 * scope=private：public 导出时本文件被 tools/release.py 的桩替换。
 */
@Component
export struct MergeBar {
  /** 当前分类：tag / series（其余类型只合并不改 nfo，服务端会说明） */
  kind: string = 'tag';
  /**
   * 已选中的分类，带名字与作品数；顺序即勾选顺序。
   * 必须是 @Prop：面板里摘掉一项时父组件会重建数组，普通成员不会跟着刷新
   * （ArkUI 里没装饰器的成员只在构造时取一次），面板就会一直显示旧列表。
   */
  @Prop picked: FacetPick[] = [];
  /** 从「已选」面板里摘掉一项（状态归页面所有，这里只上报） */
  onRemove: (id: number) => void = () => {};
  onCancel: () => void = () => {};
  onMerged: () => void = () => {};

  @State pickedSheet: boolean = false;
  @State sheet: boolean = false;
  /** 保留项 id：默认作品数最多的那个（合并后不该反而变小） */
  @State targetId: number = 0;
  @State preview: MergePreview = emptyPreview();
  @State hasPreview: boolean = false;
  @State job: MergeJob = emptyJob();
  /** pick = 正在确认；run = nfo 回写中；done = 完成；error = 出错 */
  @State phase: string = 'pick';
  @State msg: string = '';
  private timer: number = -1;
  private previewSeq: number = 0;
  private alive: boolean = true;

  aboutToDisappear(): void {
    this.alive = false; this.previewSeq++;
    this.stopPoll();
  }

  private stopPoll(): void {
    if (this.timer >= 0) {
      clearTimeout(this.timer);
      this.timer = -1;
    }
  }

  /** 目标取作品数最多的那一项：名字可以再改，作品数不能凭空变小。 */
  private defaultTarget(): number {
    if (this.picked.length === 0) {
      return 0;
    }
    let best: FacetPick = this.picked[0];
    for (let i = 1; i < this.picked.length; i++) {
      if (this.picked[i].count > best.count) {
        best = this.picked[i];
      }
    }
    return best.id;
  }

  private sourceIds(): number[] {
    const out: number[] = [];
    for (let i = 0; i < this.picked.length; i++) {
      if (this.picked[i].id !== this.targetId) {
        out.push(this.picked[i].id);
      }
    }
    return out;
  }

  private totalWorks(): number {
    let n: number = 0;
    for (let i = 0; i < this.picked.length; i++) {
      n += this.picked[i].count;
    }
    return n;
  }

  private openConfirm(): void {
    if (this.picked.length < 2) {
      return;
    }
    // 保留项可能刚被从上一次的已选里摘掉，重新兜一次底
    let still: boolean = false;
    for (let i = 0; i < this.picked.length; i++) {
      if (this.picked[i].id === this.targetId) {
        still = true;
      }
    }
    if (!still) {
      this.targetId = this.defaultTarget();
    }
    this.pickedSheet = false;
    this.previewSeq++;
    this.preview = emptyPreview();
    this.hasPreview = false;
    this.job = emptyJob();
    this.phase = 'pick';
    this.msg = '';
    // 同一个组件上不能有第二个 bindSheet（属性会被覆盖），所以「已选」面板挂在左侧入口上；
    // 关一个、开另一个要隔一拍，同一帧内切换容易被吞掉
    setTimeout(() => {
      this.sheet = true;
      this.loadPreview();
    }, 260);
  }

  private async loadPreview(): Promise<void> {
    const seq: number = ++this.previewSeq;
    const targetId: number = this.targetId; const sourceIds: number[] = this.sourceIds();
    this.preview = emptyPreview(); this.hasPreview = false; this.msg = '';
    if (targetId <= 0 || sourceIds.length === 0) { return; }
    try {
      const text: string = await httpPost(
        `${Store.I.user}/api/user/facetmerge/preview`, Store.I.token,
        JSON.stringify({ kind: this.kind, target_id: targetId, source_ids: sourceIds }));
      if (!this.alive || seq !== this.previewSeq || this.targetId !== targetId || this.phase !== 'pick') { return; }
      const p: MergePreview = safePreview(JSON.parse(text) as MergePreview);
      if (p.target.id !== targetId) { this.msg = '预览目标不匹配，请重试'; return; }
      this.preview = p; this.hasPreview = true;
    } catch (err) {
      if (!this.alive || seq !== this.previewSeq || this.targetId !== targetId || this.phase !== 'pick') { return; }
      const e = err as BusinessError;
      console.error(`[amane] facet merge preview: ${e.code} ${e.message}`);
      this.hasPreview = false;
      this.msg = e.code === 404
        ? `服务端没有合并扩展（${Store.I.user}）`
        : '预览失败，请重试';
    }
  }

  private async submit(): Promise<void> {
    const targetId: number = this.targetId; const sourceIds: number[] = this.sourceIds();
    if (this.phase === 'run' || !this.hasPreview || targetId <= 0
      || this.preview.target.id !== targetId || sourceIds.length === 0) { return; }
    const kind: string = this.kind; const previewName: string = this.preview.target.name; this.previewSeq++;
    this.phase = 'run';
    this.msg = '';
    try {
      const text: string = await httpPost(
        `${Store.I.user}/api/user/facetmerge/apply`, Store.I.token,
        JSON.stringify({ kind: kind, target_id: targetId, source_ids: sourceIds }));
      if (!this.alive) { return; }
      const parsed: Object | null = JSON.parse(text) as Object | null;
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) { this.phase = 'error'; this.msg = '合并回执异常，请核对库内结果'; return; }
      const raw: ApplyRaw = parsed as ApplyRaw;
      if (raw.ok === false) { this.phase = 'error'; this.msg = '服务端拒绝合并，请核对后重试'; return; }
      const t: MergeRef | null | undefined = raw.target;
      if ((raw.ok !== undefined && typeof raw.ok !== 'boolean')
        || (raw.kind !== undefined && raw.kind !== null && (typeof raw.kind !== 'string' || (raw.kind.length > 0 && raw.kind !== kind)))
        || (t !== undefined && t !== null && (typeof t !== 'object' || t.id !== targetId))
        || (raw.nfoTotal !== undefined && (typeof raw.nfoTotal !== 'number' || !Number.isFinite(raw.nfoTotal) || raw.nfoTotal < 0))
        || (raw.jobId !== undefined && raw.jobId !== null && (typeof raw.jobId !== 'number' || !Number.isFinite(raw.jobId) || raw.jobId < 0))) {
        this.phase = 'error'; this.msg = '合并回执异常，请核对库内结果'; return;
      }
      const r: MergeApply = safeApply(parsed as MergeApply);
      if (r.nfoTotal > 0 && r.jobId <= 0) { this.phase = 'error'; this.msg = '合并回执缺少任务号，请核对库内结果'; return; }
      if (raw.ok !== true && !(t !== undefined && t !== null && typeof raw.nfoTotal === 'number' && r.nfoTotal === 0) && r.jobId <= 0) {
        this.phase = 'error'; this.msg = '合并结果未确认，请核对库内结果'; return;
      }
      const targetName: string = r.target.name.trim().length > 0 ? r.target.name : previewName;
      const jobKind: string = r.kind.length > 0 ? r.kind : kind;
      if (r.nfoTotal <= 0 && r.jobId <= 0) {
        const doneJob: MergeJob = emptyJob(); doneJob.kind = jobKind; doneJob.targetName = targetName; doneJob.status = 'done';
        this.job = doneJob;
        this.phase = 'done';
        this.msg = '';
        this.onMerged();
        return;
      }
      this.job = {
        id: r.jobId, kind: jobKind, targetName: targetName, status: 'queued',
        total: r.nfoTotal, done: 0, skipped: 0, missing: 0, failed: 0,
        createdAt: '', updatedAt: ''
      };
      this.onMerged();
      this.poll(r.jobId);
    } catch (err) {
      if (!this.alive) { return; }
      const e = err as BusinessError;
      console.error(`[amane] facet merge apply: ${e.code} ${e.message}`);
      this.phase = 'error';
      this.msg = e.code === 502 ? '上游合并失败，库里可能没改成' : '合并请求失败，请重试';
    }
  }

  private poll(jobId: number): void {
    this.stopPoll();
    this.timer = setTimeout(() => {
      this.timer = -1;
      this.fetchJob(jobId);
    }, 1200);
  }

  private async fetchJob(jobId: number): Promise<void> {
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/user/facetmerge/job/${jobId}`, Store.I.token);
      this.job = safeJob(JSON.parse(text) as MergeJob);
      if (this.job.status === 'done' || this.job.status === 'error') {
        this.phase = this.job.status === 'done' ? 'done' : 'error';
        if (this.phase === 'error') {
          this.msg = 'nfo 回写任务异常，详见服务端日志';
        }
        return;
      }
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] facet merge job: ${e.code} ${e.message}`);
    }
    this.poll(jobId);
  }

  private progressText(): string {
    const j: MergeJob = this.job;
    const fin: number = j.done + j.skipped + j.missing + j.failed;
    return `${fin}/${j.total}`;
  }

  private summaryText(): string {
    const j: MergeJob = this.job;
    const parts: string[] = [`改写 ${j.done}`];
    if (j.skipped > 0) {
      parts.push(`无需改 ${j.skipped}`);
    }
    if (j.missing > 0) {
      parts.push(`缺 nfo ${j.missing}`);
    }
    if (j.failed > 0) {
      parts.push(`失败 ${j.failed}`);
    }
    return parts.join(' · ');
  }

  // ---------------------------------------------------------------- 已选面板

  @Builder
  PickedRow(p: FacetPick) {
    Row({ space: 8 }) {
      Column({ space: 1 }) {
        Text(p.name.length > 0 ? p.name : '未命名')
          .fontSize(13)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
        Text(this.targetId === p.id ? `${p.count} 部 · 将保留` : `${p.count} 部`)
          .fontSize(9)
          .fontColor(this.targetId === p.id ? Theme.ACCENT : Theme.TEXT_FAINT)
          .width('100%')
      }
      .alignItems(HorizontalAlign.Start)
      .layoutWeight(1)

      Text('✕')
        .fontSize(12)
        .fontColor(Theme.TEXT_DIM)
        .width(28)
        .height(28)
        .textAlign(TextAlign.Center)
        .backgroundColor(Theme.CARD)
        .borderRadius(14)
        .onClick(() => {
          this.onRemove(p.id);
        })
    }
    .width('100%')
    .padding({ top: 7, bottom: 7 })
  }

  @Builder
  PickedSheetBody() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        Text('已选')
          .fontSize(17)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
        Blank()
        Text(`${this.picked.length} 项 · 合计 ${this.totalWorks()} 部`)
          .fontSize(10)
          .fontColor(Theme.TEXT_FAINT)
      }
      .width('100%')

      Text('换搜索词接着选就行，已选不会丢；这里逐条确认，选错了直接摘掉。')
        .fontSize(10)
        .fontColor(Theme.TEXT_FAINT)
        .width('100%')

      Scroll() {
        Column() {
          ForEach(this.picked, (p: FacetPick) => {
            this.PickedRow(p)
            Divider().color(Theme.CARD_HI).strokeWidth(0.5)
          }, (p: FacetPick) => `pk-${p.id}`)
        }
        .width('100%')
      }
      .constraintSize({ maxHeight: 340 })
      .scrollBar(BarState.Off)
      .align(Alignment.Top)

      Row({ space: 10 }) {
        Text('清空')
          .fontSize(13)
          .fontColor(Theme.DANGER)
          .layoutWeight(1)
          .height(42)
          .textAlign(TextAlign.Center)
          .backgroundColor(Theme.CARD)
          .borderRadius(12)
          .onClick(() => {
            // 先收面板再清空：清空会一路改到页面的选中态。
            // 先拍一份 id 快照再逐个删，避免边删边读自己那个数组。
            this.pickedSheet = false;
            const ids: number[] = [];
            for (let i = 0; i < this.picked.length; i++) {
              ids.push(this.picked[i].id);
            }
            for (let i = 0; i < ids.length; i++) {
              this.onRemove(ids[i]);
            }
          })
        Text(this.picked.length >= 2 ? `合并这 ${this.picked.length} 项` : '至少选 2 项')
          .fontSize(13)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.picked.length >= 2 ? Theme.ON_ACCENT : '#FFFFFF')
          .layoutWeight(1.4)
          .height(42)
          .textAlign(TextAlign.Center)
          .backgroundColor(this.picked.length >= 2 ? Theme.ACCENT : Theme.CARD_HI)
          .borderRadius(12)
          .onClick(() => {
            if (this.picked.length >= 2) {
              this.openConfirm();
            }
          })
      }
      .width('100%')
    }
    .width('100%')
    .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 14, bottom: 18 })
  }

  // ---------------------------------------------------------------- 确认层

  @Builder
  TargetChips() {
    Column({ space: 6 }) {
      Text('保留哪个名字（其余并进去）')
        .fontSize(11)
        .fontColor(Theme.TEXT_FAINT)
        .width('100%')
      Flex({ wrap: FlexWrap.Wrap }) {
        ForEach(this.picked, (p: FacetPick) => {
          Text(`${p.name} · ${p.count}`)
            .fontSize(12)
            .fontColor(this.targetId === p.id ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .constraintSize({ maxWidth: 240 })
            .padding({ left: 10, right: 10, top: 6, bottom: 6 })
            .margin({ right: 6, bottom: 6 })
            .backgroundColor(this.targetId === p.id ? Theme.ACCENT : Theme.CARD)
            .borderRadius(12)
            .onClick(() => {
              if (this.targetId !== p.id) {
                this.targetId = p.id;
                this.loadPreview();
              }
            })
        }, (p: FacetPick) => `mt-${p.id}-${this.targetId === p.id ? 1 : 0}`)
      }
      .width('100%')
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }

  @Builder
  Impact() {
    Column({ space: 5 }) {
      if (this.hasPreview) {
        Text(this.preview.nfoSupported
          ? `${this.preview.works} 部影片 · 预计回写 ${this.preview.nfoExact ? '' : '约 '}${this.preview.nfoFiles} 份 nfo`
          : `${this.preview.works} 部影片（这一类不回写 nfo）`)
          .fontSize(12)
          .fontColor(Theme.TEXT)
          .width('100%')
        Text(`并掉 ${this.preview.merged} 项：` +
          this.preview.sources.map((s: MergeRef) => s.name).join('、'))
          .fontSize(10)
          .fontColor(Theme.TEXT_FAINT)
          .maxLines(3)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
        if (this.preview.nfoSupported) {
          Text('nfo 只改标签/系列那几行，其余内容原样保留；写完会校验 XML，不合法就放弃。')
            .fontSize(10)
            .fontColor(Theme.TEXT_FAINT)
            .width('100%')
        }
      } else {
        Text(this.msg.length > 0 ? this.msg : '正在估算影响面…')
          .fontSize(11)
          .fontColor(this.msg.length > 0 ? Theme.DANGER : Theme.TEXT_FAINT)
          .width('100%')
      }
      Text('合并后源项会被删除，不可撤销（可用数据库备份恢复）。')
        .fontSize(10)
        .fontColor(Theme.GOLD)
        .width('100%')
    }
    .width('100%')
    .alignItems(HorizontalAlign.Start)
  }

  @Builder
  Actions() {
    Row({ space: 10 }) {
      if (this.phase === 'pick') {
        Text('取消')
          .fontSize(13)
          .fontColor(Theme.TEXT_DIM)
          .layoutWeight(1)
          .height(42)
          .textAlign(TextAlign.Center)
          .backgroundColor(Theme.CARD)
          .borderRadius(12)
          .onClick(() => {
            this.sheet = false;
          })
        Text('合并')
          .fontSize(13)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.hasPreview ? Theme.ON_ACCENT : '#FFFFFF')
          .layoutWeight(1)
          .height(42)
          .textAlign(TextAlign.Center)
          .backgroundColor(this.hasPreview ? Theme.ACCENT : Theme.CARD_HI)
          .borderRadius(12)
          .onClick(() => {
            if (this.hasPreview && this.preview.target.id === this.targetId) {
              this.submit();
            }
          })
      } else if (this.phase === 'run') {
        Row({ space: 8 }) {
          LoadingProgress()
            .width(18)
            .height(18)
            .color(Theme.ACCENT)
          Text(`nfo 回写 ${this.progressText()}`)
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
        }
        .layoutWeight(1)
        .height(42)
        .justifyContent(FlexAlign.Center)
      } else {
        Text(this.phase === 'done' ? '完成' : '关闭')
          .fontSize(13)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.phase === 'done' ? Theme.ON_ACCENT : '#FFFFFF')
          .layoutWeight(1)
          .height(42)
          .textAlign(TextAlign.Center)
          .backgroundColor(this.phase === 'done' ? Theme.ACCENT : Theme.CARD_HI)
          .borderRadius(12)
          .onClick(() => {
            this.sheet = false;
            if (this.phase === 'done') {
              this.onCancel();
            }
          })
      }
    }
    .width('100%')
  }

  @Builder
  SheetBody() {
    Column({ space: 12 }) {
      Row({ space: 8 }) {
        Text(`合并${facetLabel(this.kind)}`)
          .fontSize(17)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
        Blank()
        Text(`已选 ${this.picked.length} 项`)
          .fontSize(10)
          .fontColor(Theme.TEXT_FAINT)
      }
      .width('100%')

      if (this.phase === 'pick') {
        this.TargetChips()
        this.Impact()
      } else if (this.phase === 'run') {
        Text(`正在把 nfo 里的旧名改成「${this.job.targetName}」`)
          .fontSize(12)
          .fontColor(Theme.TEXT)
          .width('100%')
        Text('可以先退出这一页，任务在服务端继续跑；下次合并会显示累计结果。')
          .fontSize(10)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      } else {
        Text(this.phase === 'done'
          ? `已并入「${this.job.targetName || this.preview.target.name}」`
          : '合并未完成')
          .fontSize(15)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.phase === 'done' ? Theme.TEXT : Theme.DANGER)
          .width('100%')
        if (this.job.total > 0) {
          Text(this.summaryText())
            .fontSize(12)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')
        }
        if (this.msg.length > 0) {
          Text(this.msg)
            .fontSize(10)
            .fontColor(Theme.DANGER)
            .width('100%')
        }
      }

      this.Actions()
    }
    .width('100%')
    .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 14, bottom: 18 })
  }

  build() {
    Row({ space: 10 }) {
      // 点这里看全部已选：选中的项散在列表两头，光看描边数不清
      Row({ space: 3 }) {
        Text(`已选 ${this.picked.length} 项`)
          .fontSize(12)
          .fontColor(Theme.TEXT)
        Text('›')
          .fontSize(13)
          .fontColor(Theme.TEXT_FAINT)
      }
      .padding({ left: 4, right: 4, top: 6, bottom: 6 })
      .onClick(() => {
        this.pickedSheet = true;
      })
      // 「已选」面板挂这个入口上：一个组件只能有一个 bindSheet，
      // 外层那个留给确认层，否则后绑的会把先绑的覆盖掉
      .bindSheet($$this.pickedSheet, this.PickedSheetBody(), {
        height: SheetSize.FIT_CONTENT,
        dragBar: true,
        showClose: false,
        backgroundColor: Theme.BG_RAISED
      })

      Blank()
      Text('取消')
        .fontSize(12)
        .fontColor(Theme.TEXT_DIM)
        .padding({ left: 12, right: 12, top: 6, bottom: 6 })
        .backgroundColor(Theme.CARD)
        .borderRadius(13)
        .onClick(() => {
          this.onCancel();
        })
      Text('合并…')
        .fontSize(12)
        .fontWeight(FontWeight.Bold)
        .fontColor(this.picked.length >= 2 ? Theme.ON_ACCENT : '#FFFFFF')
        .padding({ left: 16, right: 16, top: 6, bottom: 6 })
        .backgroundColor(this.picked.length >= 2 ? Theme.ACCENT : Theme.CARD_HI)
        .borderRadius(13)
        .onClick(() => {
          if (this.picked.length >= 2) {
            this.openConfirm();
          }
        })
    }
    .width('100%')
    .padding({ left: 10, right: 10, top: 7, bottom: 7 })
    .backgroundColor(Theme.BG_RAISED)
    .borderRadius(16)
    .border({ width: 1, color: Theme.CARD_HI })
    .shadow({ radius: 18, color: '#66000000', offsetY: 6 })
    // 抬到底部悬浮胶囊之上：胶囊 58 高 + 12 底距，压在它下面就点不到
    .margin({ left: 8, right: 8, bottom: TAB_SAFE })
    .bindSheet($$this.sheet, this.SheetBody(), {
      height: SheetSize.FIT_CONTENT,
      dragBar: true,
      showClose: false,
      backgroundColor: Theme.BG_RAISED
    })
  }
}
