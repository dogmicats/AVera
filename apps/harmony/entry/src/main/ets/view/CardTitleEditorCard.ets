import { LengthUnit } from '@kit.ArkUI';
import {
  ALL_TITLE_FIELDS, DEFAULT_CARD_TITLE_FIELDS, DEFAULT_CARD_TITLE_SEP,
  TitleFieldMeta, formatDisplayTitle, titleFieldLabel
} from '../common/CardTitle';
import { Haptics } from '../common/Haptics';
import { Personalize } from '../common/Personalize';
import { Theme } from '../common/Theme';
import { MediaItem } from '../common/Types';
import { SettingsRowDivider } from './SettingsKit';

const PREVIEW_SAMPLE: MediaItem = {
  id: 1,
  number: 'SSIS-816',
  title: '雨夜归途 · 翻译中文标题示例',
  original_title: '雨の夜の帰り道',
  plot: '',
  actors: ['三上悠亚', '河北彩伽', '桥本有菜'],
  tags: ['剧情'],
  studio: 'S1 NO.1 STYLE',
  series: '经典午夜系列',
  release: '2025-08-19',
  runtime: 120,
  content_type: 'video',
  score: 4.8,
  poster: '',
  fanart: '',
  updated_at: '',
  position: 0,
  duration: 0
};

const SEP_PRESETS: string[] = [' · ', ' - ', ' | ', ' '];

/**
 * 可配置卡片展示标题编辑器（DESIGN_UI_RULES.md §2.1）。
 *
 * - 支持自由勾选元素（最多 5 项）+ 上下/拖拽排序 + 分隔符切换 + 一键恢复默认；
 * - 内置实时卡片预览；改完立即全列表生效并云端同步至 `/api/v1/user/preferences`。
 */
@Component
export struct CardTitleEditorCard {
  @Prop accent: string = Theme.ACCENT;
  @Prop ink: string = Theme.ACCENT_INK;
  @Prop onAccent: string = Theme.ON_ACCENT;
  @Prop card: string = Theme.CARD;
  @Prop cardHi: string = Theme.CARD_HI;

  @State activeFields: string[] = Personalize.cardTitleFields();
  @State sep: string = Personalize.cardTitleSep();

  private commit(nextFields: string[], nextSep: string): void {
    const clean: string[] = nextFields.length > 0 ? nextFields : DEFAULT_CARD_TITLE_FIELDS.slice();
    this.activeFields = clean.slice();
    this.sep = nextSep;
    Personalize.setCardTitleConfig(clean, nextSep, true);
    Haptics.tap();
  }

  private toggleField(key: string): void {
    const idx: number = this.activeFields.indexOf(key);
    const next: string[] = this.activeFields.slice();
    if (idx >= 0) {
      if (next.length <= 1) {
        return; // 至少保留 1 项防空白卡
      }
      next.splice(idx, 1);
    } else {
      if (next.length >= 5) {
        return;
      }
      next.push(key);
    }
    this.commit(next, this.sep);
  }

  private moveField(from: number, to: number): void {
    if (from < 0 || to < 0 || from >= this.activeFields.length || to >= this.activeFields.length || from === to) {
      return;
    }
    const next: string[] = this.activeFields.slice();
    const item: string = next.splice(from, 1)[0];
    next.splice(to, 0, item);
    this.commit(next, this.sep);
  }

  private sepLabel(s: string): string {
    if (s === ' · ') {
      return '中点 ·';
    }
    if (s === ' - ') {
      return '短横 -';
    }
    if (s === ' | ') {
      return '竖线 |';
    }
    return '空格';
  }

  build() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        Text('卡片展示标题')
          .fontSize(12)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT_DIM)
        Text('全列表同步 · 云端保存')
          .fontSize(10.5)
          .fontColor(Theme.TEXT_FAINT)
          .maxLines(1)
          .layoutWeight(1)
        Text('恢复默认')
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor(this.ink)
          .onClick(() => {
            this.commit(DEFAULT_CARD_TITLE_FIELDS.slice(), DEFAULT_CARD_TITLE_SEP);
          })
      }
      .width('100%')
      .padding({ left: 4, right: 4 })
      .alignItems(VerticalAlign.Center)

      Column({ space: 12 }) {
        // 实时卡片预览区
        Column({ space: 6 }) {
          Text('实时预览（默认：番号 + 翻译标题 + 演员）')
            .fontSize(10.5)
            .fontColor(Theme.TEXT_FAINT)
            .width('100%')

          Row({ space: 10 }) {
            Stack({ alignContent: Alignment.Center }) {
              SymbolGlyph($r('sys.symbol.film'))
                .fontSize(18)
                .fontColor([Theme.alphaOf(this.ink, 0.75)])
            }
            .width(42)
            .height(60)
            .borderRadius(8)
            .backgroundColor(this.cardHi)
            .border({ width: 0.75, color: Theme.alphaOf(this.ink, 0.35) })

            Column({ space: 4 }) {
              Text(formatDisplayTitle(PREVIEW_SAMPLE, this.activeFields, this.sep).primary)
                .fontSize(13)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.TEXT)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .width('100%')

              Text(formatDisplayTitle(PREVIEW_SAMPLE, this.activeFields, this.sep).secondary || '（单元素模式）')
                .fontSize(11)
                .fontColor(Theme.TEXT_DIM)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .width('100%')

              Text(`完整串：${formatDisplayTitle(PREVIEW_SAMPLE, this.activeFields, this.sep).joined}`)
                .fontSize(10)
                .fontColor(Theme.TEXT_FAINT)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .width('100%')
            }
            .alignItems(HorizontalAlign.Start)
            .layoutWeight(1)
          }
          .width('100%')
          .padding(10)
          .backgroundColor('#121014')
          .border({ width: 0.75, color: Theme.alphaOf(this.ink, 0.32) })
          .borderRadius(12)
        }
        .width('100%')

        // 已启用元素排序列表（支持拖拽 onMove + 上下微调）
        Column({ space: 6 }) {
          Text(`当前顺序（长按拖拽或点箭头排序，最多 5 项）`)
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')

          List({ space: 6 }) {
            ForEach(this.activeFields, (key: string, idx: number) => {
              ListItem() {
                Row({ space: 8 }) {
                  Text(`${idx + 1}`)
                    .fontSize(10.5)
                    .fontWeight(FontWeight.Bold)
                    .fontColor(this.onAccent)
                    .width(20)
                    .height(20)
                    .textAlign(TextAlign.Center)
                    .backgroundColor(this.accent)
                    .borderRadius(10)
                    .fontFeature('"tnum" 1')

                  Text(titleFieldLabel(key))
                    .fontSize(13)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT)
                    .layoutWeight(1)

                  if (idx > 0) {
                    Text('↑')
                      .fontSize(13)
                      .fontColor(Theme.TEXT_DIM)
                      .width(28)
                      .height(26)
                      .textAlign(TextAlign.Center)
                      .backgroundColor('#14FFFFFF')
                      .borderRadius(8)
                      .onClick(() => {
                        this.moveField(idx, idx - 1);
                      })
                  }
                  if (idx < this.activeFields.length - 1) {
                    Text('↓')
                      .fontSize(13)
                      .fontColor(Theme.TEXT_DIM)
                      .width(28)
                      .height(26)
                      .textAlign(TextAlign.Center)
                      .backgroundColor('#14FFFFFF')
                      .borderRadius(8)
                      .onClick(() => {
                        this.moveField(idx, idx + 1);
                      })
                  }
                  if (this.activeFields.length > 1) {
                    Text('✕')
                      .fontSize(11)
                      .fontColor(Theme.DANGER)
                      .width(26)
                      .height(26)
                      .textAlign(TextAlign.Center)
                      .backgroundColor('#18FF5A5A')
                      .borderRadius(8)
                      .onClick(() => {
                        this.toggleField(key);
                      })
                  }
                }
                .width('100%')
                .padding({ left: 10, right: 10, top: 8, bottom: 8 })
                .backgroundColor(this.cardHi)
                .border({ width: 0.5, color: Theme.STROKE })
                .borderRadius(11)
              }
            }, (key: string, idx: number) => `tf-ord-${key}-${idx}-${this.activeFields.length}`)
              .onMove((from: number, to: number) => {
                this.moveField(from, to);
              })
          }
          .width('100%')
          .height(this.activeFields.length * 46)
          .scrollBar(BarState.Off)
        }
        .width('100%')

        SettingsRowDivider({ indent: 0 })

        // 可选元素池（点击开关）
        Column({ space: 6 }) {
          Text('可选元素池（点击增减）')
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')

          Flex({ wrap: FlexWrap.Wrap, space: { main: { value: 6, unit: LengthUnit.VP }, cross: { value: 6, unit: LengthUnit.VP } } }) {
            ForEach(ALL_TITLE_FIELDS, (meta: TitleFieldMeta) => {
              Text(`${this.activeFields.indexOf(meta.key) >= 0 ? '✓ ' : '+ '}${meta.label}`)
                .fontSize(11.5)
                .fontWeight(this.activeFields.indexOf(meta.key) >= 0 ? FontWeight.Medium : FontWeight.Normal)
                .fontColor(this.activeFields.indexOf(meta.key) >= 0 ? this.ink : Theme.TEXT_DIM)
                .padding({ left: 10, right: 10, top: 6, bottom: 6 })
                .backgroundColor(this.activeFields.indexOf(meta.key) >= 0
                  ? Theme.alphaOf(this.accent, 0.22) : this.cardHi)
                .border({
                  width: 0.75,
                  color: this.activeFields.indexOf(meta.key) >= 0
                    ? Theme.alphaOf(this.ink, 0.52) : Theme.STROKE
                })
                .borderRadius(Theme.R_PILL)
                .onClick(() => {
                  this.toggleField(meta.key);
                })
            }, (meta: TitleFieldMeta) => `pool-f-${meta.key}-${this.activeFields.indexOf(meta.key) >= 0 ? 1 : 0}`)
          }
          .width('100%')
        }
        .width('100%')

        // 分隔符离散胶囊
        Row({ space: 6 }) {
          Text('分隔符')
            .fontSize(11.5)
            .fontColor(Theme.TEXT_DIM)
            .margin({ right: 4 })
          ForEach(SEP_PRESETS, (s: string) => {
            Text(this.sepLabel(s))
              .fontSize(11)
              .fontWeight(this.sep === s ? FontWeight.Medium : FontWeight.Normal)
              .fontColor(this.sep === s ? this.onAccent : Theme.TEXT_DIM)
              .padding({ left: 9, right: 9, top: 5, bottom: 5 })
              .backgroundColor(this.sep === s ? this.accent : this.cardHi)
              .borderRadius(Theme.R_PILL)
              .onClick(() => {
                this.commit(this.activeFields, s);
              })
          }, (s: string) => `sep-${s}-${this.sep === s ? 1 : 0}`)
        }
        .width('100%')
        .alignItems(VerticalAlign.Center)
      }
      .width('100%')
      .padding(14)
      .backgroundColor(this.card)
      .borderRadius(18)
      .border({ width: 0.75, color: Theme.STROKE })
    }
    .width('100%')
  }
}
