import { promptAction, router } from '@kit.ArkUI';
import { pasteboard } from '@kit.BasicServicesKit';
import { AffixRule, ApiClient, TriageItem } from '../common/ApiClient';
import { Haptics } from '../common/Haptics';
import { setPageFullScreen } from '../common/PageFullscreen';
import { Theme } from '../common/Theme';
import { GlassBack, GlassCapsule, PageTitle } from '../view/GlassKit';
import { SettingsAmbientGlow, SettingsRowDivider, SettingsSectionTitle } from '../view/SettingsKit';

/**
 * 刮削异常分诊收件箱（DESIGN_DATA_SCRAPER.md §7）。
 *
 * - 强制可行动异常四元组：人话原因 + 影响范围 + 一键可执行解法 + 脱敏诊断交接；
 * - 3 秒填号重刮 + 前后缀自学习规则库管理 + 非标片优雅归档。
 */
@Entry
@Component
struct TriageInboxPage {
  @State statusFilter: string = 'open';
  @State items: TriageItem[] = [];
  @State affixes: AffixRule[] = [];
  @State loading: boolean = true;
  @State errMsg: string = '';
  @State activeEditId: number = -1;
  @State manualNumber: string = '';
  @State learnAffix: boolean = true;
  @State fixingId: number = -1;
  @State affixOpen: boolean = false;
  @State newAffixPattern: string = '';
  @State newAffixKind: string = 'prefix';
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
      promptAction.showToast({ message: msg, duration: 2200 });
    } catch (_ignored) {
      // ignore
    }
  }

  private async load(): Promise<void> {
    this.loading = true;
    this.errMsg = '';
    try {
      const res = await ApiClient.listTriageInbox(this.statusFilter);
      this.items = res.items;
      this.affixes = await ApiClient.listScraperAffixes();
    } catch (_err) {
      this.errMsg = '无法读取刮削收件箱，请确认服务器连接与登录状态';
    }
    this.loading = false;
  }

  private fileNameOf(path: string): string {
    const clean: string = path.replace(/\\/g, '/');
    const idx: number = clean.lastIndexOf('/');
    return idx >= 0 ? clean.substring(idx + 1) : clean;
  }

  private statusLabel(st: string): string {
    if (st === 'red') {
      return '阻断';
    }
    if (st === 'yellow') {
      return '存疑';
    }
    if (st === 'non_standard') {
      return '非标归档';
    }
    if (st === 'resolved') {
      return '已解决';
    }
    return st;
  }

  private statusColor(st: string): string {
    if (st === 'red') {
      return Theme.DANGER;
    }
    if (st === 'yellow') {
      return Theme.GOLD;
    }
    return '#8EE6B4';
  }

  private openQuickFix(item: TriageItem): void {
    if (this.activeEditId === item.id) {
      this.activeEditId = -1;
      return;
    }
    this.activeEditId = item.id;
    this.manualNumber = item.guessed_number;
    this.learnAffix = true;
  }

  private async submitFix(item: TriageItem): Promise<void> {
    const num: string = this.manualNumber.trim();
    if (num.length < 2) {
      this.toast('请输入有效番号（至少 2 个字符）');
      return;
    }
    this.fixingId = item.id;
    Haptics.tap();
    try {
      const res = await ApiClient.fixTriageItem(item.id, num, this.learnAffix);
      const learned: number = Array.isArray(res.learned_rules) ? res.learned_rules.length : 0;
      this.toast(learned > 0 ? `已重刮 ${num}，并学会 ${learned} 条前后缀规则` : `已提交 ${num} 重刮`);
      this.activeEditId = -1;
      await this.load();
    } catch (_err) {
      this.toast('重刮失败（需管理员权限或刮削源不可达）');
    }
    this.fixingId = -1;
  }

  private async markNonStd(item: TriageItem): Promise<void> {
    this.fixingId = item.id;
    try {
      await ApiClient.markTriageNonStandard(item.id, this.fileNameOf(item.file_path));
      this.toast('已优雅归入非标片库');
      await this.load();
    } catch (_err) {
      this.toast('归档失败（需要管理员权限）');
    }
    this.fixingId = -1;
  }

  private async copyBundle(item: TriageItem): Promise<void> {
    try {
      const txt: string = await ApiClient.getTriageDiagnostics(item.id);
      const data = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, txt);
      await pasteboard.getSystemPasteboard().setData(data);
      this.toast('已复制排障报告（不含隐私信息）');
    } catch (_err) {
      this.toast('复制失败（需要管理员权限）');
    }
  }

  private async addAffix(): Promise<void> {
    const pat: string = this.newAffixPattern.trim();
    if (pat.length < 2) {
      this.toast('请输入要剔除的站名前缀或后缀（至少 2 字符）');
      return;
    }
    try {
      await ApiClient.addScraperAffix(pat, this.newAffixKind, '');
      this.newAffixPattern = '';
      this.toast('已保存前后缀规则');
      await this.load();
    } catch (_err) {
      this.toast('新增规则失败（需要管理员权限）');
    }
  }

  private async removeAffix(rule: AffixRule): Promise<void> {
    try {
      await ApiClient.deleteScraperAffix(rule.id);
      this.toast(`已删除规则 ${rule.pattern}`);
      await this.load();
    } catch (_err) {
      this.toast('删除规则失败');
    }
  }

  private barH(): number {
    return this.topInset + 46;
  }

  @Builder
  TitleBar() {
    Column() {
      Row({ space: 10 }) {
        GlassBack({
          mat: true,
          onTap: () => {
            router.back();
          }
        })
        PageTitle({ text: '刮削异常收件箱', fs: 18 })
        Blank()
        GlassCapsule({
          label: this.loading ? '刷新中' : '刷新',
          mat: true,
          onTap: () => {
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
  TriageCard(item: TriageItem) {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
          Text(this.statusLabel(item.status))
            .fontSize(10.5)
            .fontWeight(FontWeight.Bold)
            .fontColor(this.statusColor(item.status))
            .padding({ left: 8, right: 8, top: 3, bottom: 3 })
            .backgroundColor('#18FFFFFF')
            .borderRadius(Theme.R_PILL)
          Text(this.fileNameOf(item.file_path))
            .fontSize(13)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .layoutWeight(1)
        }
        .width('100%')

        Text(item.reason_human || '未能自动匹配标准番号')
          .fontSize(12.5)
          .lineHeight(18)
          .fontColor(Theme.TEXT)
          .width('100%')

        if (item.impact_scope.length > 0) {
          Text(`影响范围：${item.impact_scope}`)
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')
        }

        if (item.suggested_fixes.length > 0) {
          Column({ space: 3 }) {
            ForEach(item.suggested_fixes, (s: string, idx: number) => {
              Text(`· ${s}`)
                .fontSize(11)
                .fontColor(Theme.ACCENT_INK)
                .width('100%')
            }, (s: string, idx: number) => `sf-${item.id}-${idx}`)
          }
          .width('100%')
        }

        if (this.activeEditId === item.id) {
          Column({ space: 10 }) {
            TextInput({ text: this.manualNumber, placeholder: '填入准确番号，如 SSIS-816' })
              .height(40)
              .backgroundColor('#141114')
              .border({ width: 0.75, color: Theme.inkAlpha(0.45) })
              .borderRadius(12)
              .fontColor(Theme.TEXT)
              .fontSize(13.5)
              .placeholderColor(Theme.TEXT_FAINT)
              .onChange((v: string) => {
                this.manualNumber = v;
              })

            Row({ space: 8 }) {
              Text('同时自学习文件名站名前后缀（后续同类自动剥离）')
                .fontSize(11)
                .fontColor(Theme.TEXT_DIM)
                .layoutWeight(1)
              Toggle({ type: ToggleType.Switch, isOn: this.learnAffix })
                .selectedColor(Theme.ACCENT)
                .onChange((on: boolean) => {
                  this.learnAffix = on;
                })
            }
            .width('100%')

            Row({ space: 8 }) {
              Button(this.fixingId === item.id ? '重刮中…' : '确认重刮')
                .layoutWeight(1)
                .height(36)
                .backgroundColor(Color.Transparent)
                .linearGradient(Theme.ctaGradient())
                .borderRadius(Theme.R_PILL)
                .fontColor(Theme.ON_ACCENT)
                .fontSize(12.5)
                .fontWeight(FontWeight.Medium)
                .enabled(this.fixingId < 0)
                .onClick(() => {
                  this.submitFix(item);
                })
              Button('取消')
                .width(72)
                .height(36)
                .backgroundColor(Theme.CARD_HI)
                .borderRadius(Theme.R_PILL)
                .fontColor(Theme.TEXT_DIM)
                .fontSize(12)
                .onClick(() => {
                  this.activeEditId = -1;
                })
            }
            .width('100%')
          }
          .width('100%')
          .padding(10)
          .backgroundColor('#121014')
          .border({ width: 0.5, color: Theme.STROKE })
          .borderRadius(12)
        } else {
          Row({ space: 8 }) {
            Button('3 秒填号重刮')
              .layoutWeight(1)
              .height(34)
              .backgroundColor(Color.Transparent)
              .linearGradient(Theme.ctaGradient())
              .borderRadius(Theme.R_PILL)
              .fontColor(Theme.ON_ACCENT)
              .fontSize(12)
              .fontWeight(FontWeight.Medium)
              .onClick(() => {
                this.openQuickFix(item);
              })
            Button('归为非标片')
              .height(34)
              .padding({ left: 12, right: 12 })
              .backgroundColor(Theme.CARD_HI)
              .border({ width: 0.5, color: Theme.STROKE_HI })
              .borderRadius(Theme.R_PILL)
              .fontColor(Theme.TEXT)
              .fontSize(11.5)
              .onClick(() => {
                this.markNonStd(item);
              })
            Button('诊断包')
              .height(34)
              .padding({ left: 10, right: 10 })
              .backgroundColor('#14FFFFFF')
              .borderRadius(Theme.R_PILL)
              .fontColor(Theme.TEXT_DIM)
              .fontSize(11)
              .onClick(() => {
                this.copyBundle(item);
              })
          }
          .width('100%')
        }
    }
    .width('100%')
    .padding(14)
    .backgroundColor(Theme.CARD)
    .border({ width: 0.75, color: item.status === 'red' ? '#48FF5A5A' : Theme.STROKE })
    .borderRadius(18)
    .clip(true)
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()

        Scroll() {
          Column({ space: 12 }) {
            Column().height(this.barH() + 6)

            Row({ space: 8 }) {
              ForEach(['open', 'non_standard', 'all'], (st: string) => {
                Text(st === 'open' ? '待处理' : (st === 'non_standard' ? '非标归档' : '全部'))
                  .layoutWeight(1)
                  .height(34)
                  .textAlign(TextAlign.Center)
                  .fontSize(12.5)
                  .fontWeight(this.statusFilter === st ? FontWeight.Medium : FontWeight.Normal)
                  .fontColor(this.statusFilter === st ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                  .backgroundColor(this.statusFilter === st ? Theme.accentAlpha(0.22) : Theme.CARD)
                  .border({
                    width: 0.75,
                    color: this.statusFilter === st ? Theme.inkAlpha(0.48) : Theme.STROKE
                  })
                  .borderRadius(Theme.R_PILL)
                  .onClick(() => {
                    this.statusFilter = st;
                    this.load();
                  })
              }, (st: string) => `tf-${st}-${this.statusFilter === st ? 1 : 0}`)
            }
            .width('100%')

            if (this.errMsg.length > 0) {
              Text(this.errMsg)
                .fontSize(12.5)
                .fontColor(Theme.DANGER)
                .width('100%')
                .padding(14)
                .backgroundColor(Theme.CARD)
                .borderRadius(16)
            } else if (this.loading) {
              Text('正在检查刮削异常记录…')
                .fontSize(13)
                .fontColor(Theme.TEXT_DIM)
                .padding({ top: 36 })
            } else if (this.items.length === 0) {
              Column({ space: 8 }) {
                Text('当前收件箱零异常')
                  .fontSize(15)
                  .fontWeight(FontWeight.Medium)
                  .fontColor('#8EE6B4')
                Text('所有扫描影片均已正常入库或归档，有新异常时自治管家会自动提醒')
                  .fontSize(12)
                  .fontColor(Theme.TEXT_DIM)
                  .textAlign(TextAlign.Center)
              }
              .width('100%')
              .padding(28)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE })
              .borderRadius(18)
            } else {
              ForEach(this.items, (it: TriageItem) => {
                this.TriageCard(it)
              }, (it: TriageItem) => `tr-${it.id}-${it.status}-${this.activeEditId === it.id ? 1 : 0}-${this.fixingId === it.id ? 1 : 0}`)
            }

            // 前后缀自学习规则库
            Column({ space: 10 }) {
              Row() {
                SettingsSectionTitle({ title: '前后缀自学习规则库', hint: `${this.affixes.length} 条` })
                Blank()
                Text(this.affixOpen ? '收起' : '管理')
                  .fontSize(11.5)
                  .fontColor(Theme.ACCENT_INK)
              }
              .width('100%')
              .onClick(() => {
                this.affixOpen = !this.affixOpen;
              })

              if (this.affixOpen) {
                Column({ space: 10 }) {
                  Row({ space: 8 }) {
                    ForEach(['prefix', 'suffix'], (k: string) => {
                      Text(k === 'prefix' ? '前缀' : '后缀')
                        .fontSize(11.5)
                        .fontColor(this.newAffixKind === k ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                        .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                        .backgroundColor(this.newAffixKind === k ? Theme.ACCENT : Theme.CARD_HI)
                        .borderRadius(Theme.R_PILL)
                        .onClick(() => {
                          this.newAffixKind = k;
                        })
                    }, (k: string) => `ak-${k}-${this.newAffixKind === k ? 1 : 0}`)
                    TextInput({ text: this.newAffixPattern, placeholder: '如 hhd800.com@' })
                      .layoutWeight(1)
                      .height(36)
                      .backgroundColor('#141114')
                      .border({ width: 0.75, color: Theme.STROKE })
                      .borderRadius(10)
                      .fontColor(Theme.TEXT)
                      .fontSize(12.5)
                      .onChange((v: string) => {
                        this.newAffixPattern = v;
                      })
                    Button('添加')
                      .height(36)
                      .padding({ left: 12, right: 12 })
                      .backgroundColor(Theme.ACCENT)
                      .fontColor(Theme.ON_ACCENT)
                      .fontSize(12)
                      .borderRadius(10)
                      .onClick(() => {
                        this.addAffix();
                      })
                  }
                  .width('100%')

                  if (this.affixes.length === 0) {
                    Text('暂无自定义前后缀规则；填号重刮并勾选「自学习」会自动沉淀到这里')
                      .fontSize(11.5)
                      .fontColor(Theme.TEXT_FAINT)
                      .width('100%')
                  } else {
                    ForEach(this.affixes, (rule: AffixRule, idx: number) => {
                      Column() {
                        if (idx > 0) {
                          SettingsRowDivider({ indent: 0 })
                        }
                        Row({ space: 8 }) {
                          Text(rule.kind === 'suffix' ? '后缀' : '前缀')
                            .fontSize(10)
                            .fontColor(Theme.ACCENT_INK)
                            .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                            .backgroundColor(Theme.accentAlpha(0.18))
                            .borderRadius(6)
                          Text(rule.pattern)
                            .fontSize(12.5)
                            .fontColor(Theme.TEXT)
                            .layoutWeight(1)
                          Text('删除')
                            .fontSize(11)
                            .fontColor(Theme.DANGER)
                            .onClick(() => {
                              this.removeAffix(rule);
                            })
                        }
                        .width('100%')
                        .padding({ top: 8, bottom: 8 })
                      }
                    }, (rule: AffixRule) => `af-${rule.id}-${rule.pattern}`)
                  }
                }
                .width('100%')
                .padding(14)
                .backgroundColor(Theme.CARD)
                .border({ width: 0.75, color: Theme.STROKE })
                .borderRadius(16)
              }
            }
            .width('100%')
            .padding({ top: 6 })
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
