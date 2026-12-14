import { router } from '@kit.ArkUI';
import { ApiClient, CaretakerDigest } from '../common/ApiClient';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { SettingsChevron, SettingsIconTile } from './SettingsKit';

/**
 * 自治管家一级战报卡片（DESIGN_CARETAKER_ECOSYSTEM.md §1.3）。
 *
 * 一级页面只呈现克制、可扫读的成果战报与待处理计数；
 * 全部明细、任务开关、立即巡检与存疑处理统一进入次级页 `CaretakerPage` / `TriageInboxPage`。
 */
@Component
export struct CaretakerDigestCard {
  @Prop @Watch('onRefresh') refreshKey: number = 0;
  @State digest: CaretakerDigest | undefined = undefined;
  @State loading: boolean = false;
  @State offline: boolean = false;

  aboutToAppear(): void {
    this.load();
  }

  onRefresh(): void {
    this.load();
  }

  private async load(): Promise<void> {
    if (!Store.I.ready || Store.I.token.length === 0) {
      return;
    }
    this.loading = true;
    try {
      this.digest = await ApiClient.getCaretakerDigest();
      this.offline = false;
    } catch (_err) {
      this.offline = true;
    }
    this.loading = false;
  }

  private attentionCount(): number {
    if (this.digest === undefined) {
      return 0;
    }
    return this.digest.open_incidents_count + this.digest.open_triage_count;
  }

  private headlineText(): string {
    if (this.digest !== undefined && this.digest.headline.length > 0) {
      return this.digest.headline;
    }
    if (this.loading) {
      return '正在汇总自治管家最新巡检战报…';
    }
    if (this.offline) {
      return '暂未连上自治管家接口，点击进入详情页重试或查看任务';
    }
    return '片库自治管家已就位，后台按 SLA 自动守护片库健康';
  }

  build() {
    Column({ space: 10 }) {
      Row({ space: 10 }) {
        SettingsIconTile({ icon: $r('sys.symbol.checkmark_shield'), tileSize: 36, iconSize: 17 })
        Column({ space: 2 }) {
          Row({ space: 6 }) {
            Text('片库自治管家')
              .fontSize(14.5)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
              .maxLines(1)
            if (this.digest !== undefined) {
              Text(`${this.digest.healthy_jobs}/${this.digest.total_jobs} 正常`)
                .fontSize(10)
                .fontWeight(FontWeight.Medium)
                .fontColor(this.attentionCount() > 0 ? Theme.GOLD : '#8EE6B4')
                .fontFeature('"tnum" 1')
                .maxLines(1)
                .padding({ left: 7, right: 7, top: 2, bottom: 2 })
                .backgroundColor(this.attentionCount() > 0 ? '#24F2C14E' : '#2045B075')
                .borderRadius(Theme.R_PILL)
            }
          }
          .alignItems(VerticalAlign.Center)

          Text('SLA 守护 · 异常分诊 · 定时维护')
            .fontSize(10.5)
            .fontColor(Theme.TEXT_FAINT)
            .maxLines(1)
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)

        SettingsChevron({ glyphSize: 13 })
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      Text(this.headlineText())
        .fontSize(12.5)
        .lineHeight(18)
        .fontColor(Theme.TEXT_DIM)
        .maxLines(3)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .width('100%')

      Row({ space: 8 }) {
        if (this.digest !== undefined && this.digest.open_triage_count > 0) {
          Row({ space: 4 }) {
            Text(`刮削收件箱 ${this.digest.open_triage_count}`)
              .fontSize(11)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ON_ACCENT)
              .fontFeature('"tnum" 1')
              .maxLines(1)
          }
          .padding({ left: 10, right: 10, top: 5, bottom: 5 })
          .borderRadius(Theme.R_PILL)
          .linearGradient(Theme.ctaGradient())
          .onClick(() => {
            router.pushUrl({ url: 'pages/TriageInboxPage' });
          })
        } else {
          Text('刮削收件箱')
            .fontSize(11)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ACCENT_INK)
            .maxLines(1)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(Theme.accentAlpha(0.18))
            .border({ width: 0.5, color: Theme.inkAlpha(0.42) })
            .borderRadius(Theme.R_PILL)
            .onClick(() => {
              router.pushUrl({ url: 'pages/TriageInboxPage' });
            })
        }

        Text('分来源订阅池')
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .padding({ left: 10, right: 10, top: 5, bottom: 5 })
          .backgroundColor('#18FFFFFF')
          .border({ width: 0.5, color: '#28FFFFFF' })
          .borderRadius(Theme.R_PILL)
          .onClick(() => {
            router.pushUrl({ url: 'pages/SubscriptionPoolPage' });
          })

        Blank()

        Text('查看详情 ›')
          .fontSize(11)
          .fontColor(Theme.ACCENT_INK)
          .maxLines(1)
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)
    }
    .width('100%')
    .padding(14)
    .backgroundColor(Theme.CARD)
    .linearGradient({
      angle: 138,
      colors: [[Theme.accentAlpha(0.14), 0.0], ['#00000000', 0.65]]
    })
    .border({ width: 0.75, color: Theme.inkAlpha(0.32) })
    .borderRadius(18)
    .clip(true)
    .onClick(() => {
      router.pushUrl({ url: 'pages/CaretakerPage' });
    })
  }
}
