import { httpGet, httpPost } from '../common/Http';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';

interface CorrectionSourceInfo {
  id: number;
  item_id: number;
  title: string;
  number: string;
  file_name: string;
  folder_name: string;
  library_name: string;
  version: string;
  item_stamp: string;
}

interface CurrentCreatorInfo {
  id: number;
  name: string;
}

interface CorrectionContextResp {
  ok?: boolean;
  source?: CorrectionSourceInfo;
  current_creators?: CurrentCreatorInfo[];
  suggested_term?: string;
  detail?: string;
}

interface WorkCandidate {
  item_id: number;
  number: string;
  title: string;
  impact_text?: string;
}

interface CreatorCandidate {
  creator_id: number;
  name: string;
  item_count: number;
  impact_text?: string;
}

interface CanCreateCreator {
  allowed?: boolean;
  clean_name?: string;
  reason?: string;
}

interface CorrectionPreviewResp {
  ok?: boolean;
  source_version?: string;
  item_stamp?: string;
  multi_version_warning?: string;
  work_candidates?: WorkCandidate[];
  creator_candidates?: CreatorCandidate[];
  can_create_creator?: CanCreateCreator;
  can_save_folder_rule?: boolean;
  detail?: string;
}

interface CorrectionApplyResp {
  ok?: boolean;
  op_id?: number;
  receipt_text?: string;
  detail?: string;
}

interface CorrectionUndoResp {
  ok?: boolean;
  receipt_text?: string;
}

/**
 * 识别错了？安全纠错与精确撤销面板（同步 Web SourceCorrectionSheet）：
 *  - 调用 `/api/v1/catalog/sources/{sourceId}/correction-context` & `correction-preview`；
 *  - 支持把单文件改绑到正确作品（move_to_work）或归属到正确国产/网黄博主（set_creator，支持新建博主）；
 *  - 生效后展示回执卡片并支持一键精确撤销（`/api/v1/catalog/corrections/{opId}/undo`）。
 */
@Component
export struct SourceCorrectionSheet {
  @Prop sourceId: number = 0;
  onClose?: () => void;
  onApplied?: () => void;

  @State loading: boolean = true;
  @State previewing: boolean = false;
  @State applying: boolean = false;
  @State undoing: boolean = false;
  @State errorText: string = '';
  @State fileName: string = '';
  @State folderName: string = '';
  @State libraryName: string = '';
  @State currentTitle: string = '';
  @State term: string = '';
  @State sourceVersion: string = '';
  @State itemStamp: string = '';
  @State multiWarning: string = '';
  @State workCandidates: WorkCandidate[] = [];
  @State creatorCandidates: CreatorCandidate[] = [];
  @State canCreateAllowed: boolean = false;
  @State canCreateName: string = '';
  @State canSaveFolderRule: boolean = false;
  @State saveFolderRule: boolean = false;
  @State currentCreators: CurrentCreatorInfo[] = [];
  @State replaceCreatorId: number = 0; // 0 = 追加新署名，>0 = 精准替换该错误署名

  // 选中态：'work' | 'creator' | 'new_creator' | ''
  @State choiceKind: string = '';
  @State choiceId: number = 0;
  @State choiceLabel: string = '';

  // 生效回执
  @State receiptOpId: number = 0;
  @State receiptText: string = '';
  @State receiptUndone: boolean = false;

  aboutToAppear(): void {
    this.loadContext();
  }

  private async loadContext(): Promise<void> {
    if (this.sourceId <= 0) {
      this.loading = false;
      this.errorText = '未找到可纠错的文件记录';
      return;
    }
    this.loading = true;
    this.errorText = '';
    try {
      const raw: string = await httpGet(
        `${Store.I.user}/api/v1/catalog/sources/${this.sourceId}/correction-context`,
        Store.I.token
      );
      const data: CorrectionContextResp = JSON.parse(raw) as CorrectionContextResp;
      if (data.source !== undefined) {
        this.fileName = data.source.file_name || '';
        this.folderName = data.source.folder_name || '';
        this.libraryName = data.source.library_name || '';
        this.currentTitle = data.source.number.length > 0
          ? `${data.source.number} · ${data.source.title}` : data.source.title;
        this.sourceVersion = data.source.version || '';
        this.itemStamp = data.source.item_stamp || '';
      }
      if (Array.isArray(data.current_creators)) {
        this.currentCreators = data.current_creators;
        this.replaceCreatorId = data.current_creators.length === 1 ? data.current_creators[0].id : 0;
      } else {
        this.currentCreators = [];
        this.replaceCreatorId = 0;
      }
      this.term = data.suggested_term || '';
      this.loading = false;
      await this.runPreview();
    } catch (_err) {
      this.loading = false;
      this.errorText = '无法读取该文件的纠错信息（需要管理员权限）';
    }
  }

  private previewSeq: number = 0;

  private async runPreview(): Promise<void> {
    if (this.sourceId <= 0) {
      return;
    }
    const seq: number = ++this.previewSeq;
    // 发起新一轮检索时立即清除上一轮选择，防止误提交旧目标
    this.choiceKind = '';
    this.choiceId = 0;
    this.choiceLabel = '';
    this.saveFolderRule = false;
    this.previewing = true;
    this.errorText = '';
    try {
      const body: Record<string, Object> = {
        'term': this.term.trim(),
        'include_siblings': false
      };
      if (this.replaceCreatorId > 0) {
        body['replace_creator_id'] = this.replaceCreatorId;
      }
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/catalog/sources/${this.sourceId}/correction-preview`,
        Store.I.token,
        JSON.stringify(body)
      );
      if (seq !== this.previewSeq) { return; }
      const pv: CorrectionPreviewResp = JSON.parse(raw) as CorrectionPreviewResp;
      if (pv.source_version !== undefined && pv.source_version.length > 0) {
        this.sourceVersion = pv.source_version;
      }
      if (pv.item_stamp !== undefined) {
        this.itemStamp = pv.item_stamp;
      }
      this.multiWarning = pv.multi_version_warning || '';
      this.workCandidates = Array.isArray(pv.work_candidates) ? pv.work_candidates : [];
      this.creatorCandidates = Array.isArray(pv.creator_candidates) ? pv.creator_candidates : [];
      this.canCreateAllowed = pv.can_create_creator !== undefined && pv.can_create_creator.allowed === true;
      this.canCreateName = pv.can_create_creator !== undefined && pv.can_create_creator.clean_name !== undefined
        ? pv.can_create_creator.clean_name : '';
      this.canSaveFolderRule = pv.can_save_folder_rule === true;
      this.choiceKind = '';
      this.choiceId = 0;
      this.choiceLabel = '';
    } catch (_err) {
      if (seq === this.previewSeq) {
        this.workCandidates = [];
        this.creatorCandidates = [];
        this.errorText = '查询候选目标失败，请稍后重试';
      }
    } finally {
      if (seq === this.previewSeq) {
        this.previewing = false;
      }
    }
  }

  private async submitApply(): Promise<void> {
    if (this.applying || this.previewing || this.choiceKind.length === 0 || this.sourceVersion.length === 0) {
      return;
    }
    this.applying = true;
    this.errorText = '';
    try {
      const payload: Record<string, Object> = {
        'action': this.choiceKind === 'work' ? 'move_to_work' : 'set_creator',
        'source_version': this.sourceVersion,
        'item_stamp': this.itemStamp,
        'save_folder_rule': this.canSaveFolderRule && this.saveFolderRule
      };
      if (this.choiceKind === 'work') {
        payload['target_item_id'] = this.choiceId;
      } else if (this.choiceKind === 'creator') {
        payload['target_creator_id'] = this.choiceId;
        if (this.replaceCreatorId > 0) {
          payload['replace_creator_id'] = this.replaceCreatorId;
        }
      } else if (this.choiceKind === 'new_creator') {
        payload['create_creator_name'] = this.canCreateName;
        if (this.replaceCreatorId > 0) {
          payload['replace_creator_id'] = this.replaceCreatorId;
        }
      }
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/catalog/sources/${this.sourceId}/correction-apply`,
        Store.I.token,
        JSON.stringify(payload)
      );
      const res: CorrectionApplyResp = JSON.parse(raw) as CorrectionApplyResp;
      if (res.ok === true) {
        this.receiptOpId = res.op_id !== undefined ? res.op_id : 0;
        this.receiptText = res.receipt_text || `已修正归属至「${this.choiceLabel}」`;
        this.receiptUndone = false;
        if (this.onApplied !== undefined) {
          this.onApplied();
        }
      } else {
        this.errorText = res.detail || '修正未生效，请刷新后重试';
      }
    } catch (_err) {
      this.errorText = '提交修正失败，可能原文件已被更新，请刷新重试';
    } finally {
      this.applying = false;
    }
  }

  private async submitUndo(): Promise<void> {
    if (this.undoing || this.receiptOpId <= 0 || this.receiptUndone) {
      return;
    }
    this.undoing = true;
    this.errorText = '';
    try {
      const raw: string = await httpPost(
        `${Store.I.user}/api/v1/catalog/corrections/${this.receiptOpId}/undo`,
        Store.I.token,
        '{}'
      );
      const res: CorrectionUndoResp = JSON.parse(raw) as CorrectionUndoResp;
      if (res.ok === true) {
        this.receiptUndone = true;
        this.receiptText = res.receipt_text || '已撤销本次修正，恢复原归属';
        if (this.onApplied !== undefined) {
          this.onApplied();
        }
      }
    } catch (_err) {
      this.errorText = '撤销失败，请刷新确认当前状态';
    } finally {
      this.undoing = false;
    }
  }

  build() {
    Stack({ alignContent: Alignment.Bottom }) {
      Column()
        .width('100%')
        .height('100%')
        .backgroundColor('#99000000')
        .onClick(() => {
          if (this.onClose !== undefined) {
            this.onClose();
          }
        })

      Column({ space: 12 }) {
        Row() {
          Column({ space: 2 }) {
            Text('识别错了？安全纠错')
              .fontSize(16)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
            Text('只修正归属，绝不删除原视频文件；生效后支持一键撤销')
              .fontSize(11)
              .fontColor(Theme.TEXT_DIM)
          }
          .alignItems(HorizontalAlign.Start)
          .layoutWeight(1)

          Text('关闭')
            .fontSize(13)
            .fontColor(Theme.TEXT_DIM)
            .padding({ left: 10, right: 4, top: 6, bottom: 6 })
            .onClick(() => {
              if (this.onClose !== undefined) {
                this.onClose();
              }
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
        } else if (this.receiptOpId > 0) {
          Column({ space: 10 }) {
            Text(this.receiptUndone ? '已撤销本次修正' : '修正已生效')
              .fontSize(15)
              .fontWeight(FontWeight.Bold)
              .fontColor(this.receiptUndone ? Theme.TEXT_DIM : '#6EE7B7')
            Text(this.receiptText)
              .fontSize(13)
              .fontColor(Theme.TEXT)
              .lineHeight(20)
            Row({ space: 10 }) {
              if (!this.receiptUndone) {
                Button(this.undoing ? '撤销中…' : '撤销本次修正')
                  .height(38)
                  .fontSize(13)
                  .fontColor(Theme.TEXT)
                  .backgroundColor(Theme.BG_RAISED)
                  .borderRadius(10)
                  .layoutWeight(1)
                  .enabled(!this.undoing)
                  .onClick(() => {
                    this.submitUndo();
                  })
              }
              Button('完成')
                .height(38)
                .fontSize(13)
                .fontColor(Theme.ON_ACCENT)
                .backgroundColor(Theme.ACCENT)
                .borderRadius(10)
                .layoutWeight(1)
                .onClick(() => {
                  if (this.onClose !== undefined) {
                    this.onClose();
                  }
                })
            }
            .width('100%')
          }
          .width('100%')
          .padding(14)
          .backgroundColor(Theme.CARD)
          .borderRadius(14)
        } else {
          // 当前文件摘要
          Column({ space: 3 }) {
            Text(this.fileName.length > 0 ? this.fileName : `文件 #${this.sourceId}`)
              .fontSize(12.5)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.TEXT)
              .maxLines(2)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
            Text(`${this.libraryName}${this.folderName.length > 0 ? ' · ' + this.folderName : ''}`)
              .fontSize(11)
              .fontColor(Theme.TEXT_FAINT)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
          }
          .width('100%')
          .padding(10)
          .backgroundColor(Theme.CARD)
          .borderRadius(10)
          .alignItems(HorizontalAlign.Start)

          if (this.multiWarning.length > 0) {
            Text(this.multiWarning)
              .fontSize(11.5)
              .fontColor('#FCD34D')
              .width('100%')
          }

          // 搜索目标作品或博主
          Row({ space: 8 }) {
            TextInput({ text: this.term, placeholder: '输入正确番号、片名或网黄名字…' })
              .height(38)
              .fontSize(13)
              .fontColor(Theme.TEXT)
              .placeholderColor(Theme.TEXT_FAINT)
              .backgroundColor(Theme.CARD)
              .borderRadius(10)
              .padding({ left: 12, right: 12 })
              .layoutWeight(1)
              .onChange((v: string) => {
                this.term = v;
              })
            Button(this.previewing ? '查中…' : '查找')
              .height(38)
              .fontSize(13)
              .fontColor(Theme.ON_ACCENT)
              .backgroundColor(Theme.ACCENT)
              .borderRadius(10)
              .enabled(!this.previewing)
              .onClick(() => {
                this.runPreview();
              })
          }
          .width('100%')

          if (this.errorText.length > 0) {
            Text(this.errorText)
              .fontSize(12)
              .fontColor('#FF8FA0')
              .width('100%')
          }

          Scroll() {
            Column({ space: 8 }) {
              if (this.workCandidates.length > 0) {
                Text('移到正确作品')
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                ForEach(this.workCandidates.slice(0, 6), (w: WorkCandidate) => {
                  Row({ space: 8 }) {
                    Column({ space: 2 }) {
                      Text(w.number.length > 0 ? `${w.number} · ${w.title}` : w.title)
                        .fontSize(13)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.TEXT)
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                      if (w.impact_text !== undefined && w.impact_text.length > 0) {
                        Text(w.impact_text)
                          .fontSize(11)
                          .fontColor(Theme.TEXT_FAINT)
                          .maxLines(1)
                      }
                    }
                    .layoutWeight(1)
                    .alignItems(HorizontalAlign.Start)

                    if (this.choiceKind === 'work' && this.choiceId === w.item_id) {
                      Text('已选 ✓').fontSize(11.5).fontColor(Theme.ACCENT_INK)
                    }
                  }
                  .width('100%')
                  .padding(10)
                  .backgroundColor(this.choiceKind === 'work' && this.choiceId === w.item_id
                    ? Theme.accentAlpha(0.20) : Theme.CARD)
                  .borderRadius(10)
                  .border({
                    width: 0.75,
                    color: this.choiceKind === 'work' && this.choiceId === w.item_id
                      ? Theme.ACCENT : Theme.STROKE
                  })
                  .onClick(() => {
                    this.choiceKind = 'work';
                    this.choiceId = w.item_id;
                    this.choiceLabel = w.number.length > 0 ? w.number : w.title;
                  })
                }, (w: WorkCandidate) => `cw-${w.item_id}`)
              }

              if (this.creatorCandidates.length > 0 || (this.canCreateAllowed && this.canCreateName.length > 0)) {
                Text('归属到国产/网黄博主')
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                  .margin({ top: 4 })
                if (this.currentCreators.length >= 2) {
                  Column({ space: 6 }) {
                    Text('多人署名处理方式（选一个替换错误署名，或仅追加）：')
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                      .width('100%')
                    Flex({ wrap: FlexWrap.Wrap }) {
                      ForEach(this.currentCreators, (cc: CurrentCreatorInfo) => {
                        Text(`替换「${cc.name}」`)
                          .fontSize(11)
                          .fontColor(this.replaceCreatorId === cc.id ? Theme.ON_ACCENT : Theme.TEXT)
                          .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                          .backgroundColor(this.replaceCreatorId === cc.id ? Theme.ACCENT : Theme.BG_RAISED)
                          .borderRadius(8)
                          .margin({ right: 6, bottom: 4 })
                          .onClick(() => {
                            this.replaceCreatorId = cc.id;
                            this.runPreview();
                          })
                      }, (cc: CurrentCreatorInfo) => `rc-${cc.id}-${this.replaceCreatorId}`)
                      Text('仅追加新署名')
                        .fontSize(11)
                        .fontColor(this.replaceCreatorId === 0 ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                        .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                        .backgroundColor(this.replaceCreatorId === 0 ? Theme.ACCENT : Theme.BG_RAISED)
                        .borderRadius(8)
                        .margin({ bottom: 4 })
                        .onClick(() => {
                          this.replaceCreatorId = 0;
                          this.runPreview();
                        })
                    }
                    .width('100%')
                  }
                  .width('100%')
                  .padding(8)
                  .backgroundColor(Theme.CARD)
                  .borderRadius(10)
                  .border({ width: 0.5, color: Theme.STROKE })
                }
                ForEach(this.creatorCandidates.slice(0, 6), (c: CreatorCandidate) => {
                  Row({ space: 8 }) {
                    Column({ space: 2 }) {
                      Text(`${c.name}（${c.item_count} 部）`)
                        .fontSize(13)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.TEXT)
                      if (c.impact_text !== undefined && c.impact_text.length > 0) {
                        Text(c.impact_text)
                          .fontSize(11)
                          .fontColor(Theme.TEXT_FAINT)
                      }
                    }
                    .layoutWeight(1)
                    .alignItems(HorizontalAlign.Start)

                    if (this.choiceKind === 'creator' && this.choiceId === c.creator_id) {
                      Text('已选 ✓').fontSize(11.5).fontColor(Theme.ACCENT_INK)
                    }
                  }
                  .width('100%')
                  .padding(10)
                  .backgroundColor(this.choiceKind === 'creator' && this.choiceId === c.creator_id
                    ? Theme.accentAlpha(0.20) : Theme.CARD)
                  .borderRadius(10)
                  .border({
                    width: 0.75,
                    color: this.choiceKind === 'creator' && this.choiceId === c.creator_id
                      ? Theme.ACCENT : Theme.STROKE
                  })
                  .onClick(() => {
                    this.choiceKind = 'creator';
                    this.choiceId = c.creator_id;
                    this.choiceLabel = c.name;
                  })
                }, (c: CreatorCandidate) => `cc-${c.creator_id}`)

                if (this.canCreateAllowed && this.canCreateName.length > 0) {
                  Row({ space: 8 }) {
                    Text(`新建博主「${this.canCreateName}」并归入`)
                      .fontSize(13)
                      .fontColor(Theme.ACCENT_INK)
                      .layoutWeight(1)
                    if (this.choiceKind === 'new_creator') {
                      Text('已选 ✓').fontSize(11.5).fontColor(Theme.ACCENT_INK)
                    }
                  }
                  .width('100%')
                  .padding(10)
                  .backgroundColor(this.choiceKind === 'new_creator' ? Theme.accentAlpha(0.22) : Theme.CARD)
                  .borderRadius(10)
                  .border({
                    width: 0.75,
                    color: this.choiceKind === 'new_creator' ? Theme.ACCENT : Theme.STROKE
                  })
                  .onClick(() => {
                    this.choiceKind = 'new_creator';
                    this.choiceId = 0;
                    this.choiceLabel = this.canCreateName;
                  })
                }
              }

              if (!this.previewing && this.workCandidates.length === 0
                && this.creatorCandidates.length === 0 && !this.canCreateAllowed) {
                Text('没有匹配到候选目标，试试输入更精准的番号或博主名')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_FAINT)
                  .padding({ top: 14, bottom: 14 })
              }
            }
            .width('100%')
          }
          .constraintSize({ maxHeight: 260 })
          .scrollBar(BarState.Off)
          .width('100%')

          if (this.canSaveFolderRule && this.choiceKind !== 'work' && this.choiceKind.length > 0) {
            Row() {
              Text('以后同文件夹新片也默认归给这位博主')
                .fontSize(12)
                .fontColor(Theme.TEXT_DIM)
                .layoutWeight(1)
              Toggle({ type: ToggleType.Switch, isOn: this.saveFolderRule })
                .selectedColor(Theme.ACCENT)
                .onChange((on: boolean) => {
                  this.saveFolderRule = on;
                })
            }
            .width('100%')
          }

          Button(this.applying ? '正在修正…' : (this.choiceLabel.length > 0 ? `确认修正为「${this.choiceLabel}」` : '请先选择一个目标'))
            .width('100%')
            .height(42)
            .fontSize(14)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ON_ACCENT)
            .backgroundColor(this.choiceKind.length > 0 ? Theme.ACCENT : '#33FFFFFF')
            .borderRadius(12)
            .enabled(!this.applying && this.choiceKind.length > 0)
            .onClick(() => {
              this.submitApply();
            })
        }
      }
      .width('100%')
      .padding({ left: 16, right: 16, top: 16, bottom: 28 })
      .backgroundColor(Theme.BG_RAISED)
      .borderRadius({ topLeft: 20, topRight: 20 })
      .border({ width: { top: 0.75 }, color: Theme.STROKE })
      .onClick(() => {
        // 阻止点击穿透关闭
      })
    }
    .width('100%')
    .height('100%')
  }
}
