import { router } from '@kit.ArkUI';
import { AppConfig } from '../common/AppConfig';
import { Theme } from '../common/Theme';
import { setPageFullScreen } from '../common/PageFullscreen';
import { GlassGlyph, PageTitle, GlassBack} from '../view/GlassKit';
import { SettingsAmbientGlow } from '../view/SettingsKit';

/**
 * 设置 · 管理工具（二级页，2026-11-15 建立）。
 *
 * 以前「数据与入库」「归档管理」是设置一级页里两行并列的入口，都属于「管理别人看不见的后台队列」。
 * 合成一个入口后：
 *  - 一级页只留一行，命名按用途（管理工具），不按功能名；
 *  - 两个开关的下沉：入库看 `ENABLE_INGEST`（self 通道），「归档」看 `ENABLE_OK`（私有扩展装没装），
 *    规则原样搬过来，public 包里两行都不出现，此时整页给一句说明，不留空白。
 *
 * 行为零变化：两行只是转发到原页面（`IngestManagerPage` / `OkManagerPage`）。
 */

interface ToolRow {
  key: string;
  label: string;
  desc: string;
  url: string;
  /** 只有这些开关打开才显示（与设置页原来的 visible() 判定完全一致）。 */
  ingestOnly?: boolean;
  okOnly?: boolean;
}

const ROWS: ToolRow[] = [
  {
    key: 'ingest', label: '入库队列',
    desc: '待入库 / 失败、重试、清理台账',
    url: 'pages/IngestManagerPage', ingestOnly: true
  },
  {
    key: 'ok', label: '「归档」队列',
    desc: '标了「归档」的片子：待清理 / 已清理、取消、重新排队',
    url: 'pages/OkManagerPage', okOnly: true
  }
];

@Entry
@Component
struct ToolsPage {
  private visible(r: ToolRow): boolean {
    if (r.ingestOnly === true && !AppConfig.ENABLE_INGEST) {
      return false;
    }
    if (r.okOnly === true && !AppConfig.ENABLE_OK) {
      return false;
    }
    return true;
  }

  private rows(): ToolRow[] {
    return ROWS.filter((r: ToolRow) => this.visible(r));
  }

  @Builder
  ToolRowView(r: ToolRow, first: boolean) {
    Column() {
      if (!first) {
        Divider()
          .strokeWidth(1)
          .color(Theme.CARD_HI)
      }
      Row({ space: 12 }) {
        Column({ space: 3 }) {
          Text(r.label)
            .fontSize(15)
            .fontColor(Theme.TEXT)
          Text(r.desc)
            .fontSize(11)
            .fontColor(Theme.TEXT_FAINT)
            .maxLines(2)
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)
        Text('›')
          .fontSize(20)
          .fontColor(Theme.TEXT_FAINT)
      }
      .width('100%')
      .padding({ left: 14, right: 14, top: 12, bottom: 12 })
      .onClick(() => {
        router.pushUrl({ url: r.url });
      })
    }
    .width('100%')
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
        PageTitle({ text: '管理工具', fs: 18 })
        Blank()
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

  @StorageProp('amaneTopInset') topInset: number = 30;

  /** 导航栈（六十改）：整页套 Navigation 只为拿到「标题栏」这个材质落点。 */
  private navStack: NavPathStack = new NavPathStack();

  /** 标题栏实际高度（内容要让开这么多）。 */
  private barH(): number {
    return this.topInset + 46;
  }

  /** 标题栏配置：高度 = 状态栏 + 46，内容行落在状态栏下面（与媒体库同一套）。 */
  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleBar();
      },
      height: 46 + this.topInset
    };
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()
        Column() {

        Scroll() {
          Column({ space: 12 }) {

          // 六十改：标题栏浮在内容之上 —— 首屏落在玻璃下方，一滚动就从玻璃底下穿过去，
          // 材质才有颜色可采样。
          Blank().height(this.barH())
            if (this.rows().length > 0) {
              Column() {
                ForEach(this.rows(), (r: ToolRow, idx: number) => {
                  this.ToolRowView(r, idx === 0)
                }, (r: ToolRow) => `tool-${r.key}`)
              }
              .width('100%')
              .backgroundColor(Theme.CARD)
              .borderRadius(16)
              .border({ width: 0.75, color: Theme.STROKE })
              .clip(true)

              Text('这些队列跑在服务器上，改完立刻按新状态重试；本页不删影片文件。')
                .fontSize(10)
                .fontColor(Theme.TEXT_FAINT)
                .width('100%')
                .lineHeight(16)
            } else {
              Column({ space: 6 }) {
                Text('这个版本没有开放管理工具')
                  .fontSize(13)
                  .fontColor(Theme.TEXT_DIM)
                Text('入库队列与「归档」清理属于自用版功能，公开版不带这两项。')
                  .fontSize(10)
                  .fontColor(Theme.TEXT_FAINT)
                  .lineHeight(16)
              }
              .width('100%')
              .padding(16)
              .backgroundColor(Theme.CARD)
              .borderRadius(16)
              .border({ width: 0.75, color: Theme.STROKE })
              .alignItems(HorizontalAlign.Start)
            }
          }
          .width('100%')
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.pageBottomSafe() })
        }
        .layoutWeight(1)
        // 同 OrganizePage：Scroll 内容默认垂直居中，显式靠上
        .align(Alignment.Top)
        .scrollBar(BarState.Off)
        .edgeEffect(EdgeEffect.Spring)
      }
      .width('100%')
      .height('100%')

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