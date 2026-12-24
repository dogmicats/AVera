import { router } from '@kit.ArkUI';
import { setPageFullScreen } from '../common/PageFullscreen';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { GlassBack, PageTitle } from '../view/GlassKit';
import { SettingsAmbientGlow } from '../view/SettingsKit';
import { LocalCopiesManageCard } from './LocalCopies';
import { DownloadsCenterCard } from '../view/DownloadsCenterCard';

/**
 * 管理员「本地保存」独立管理页：将服务端网盘片源保存到电脑或 NAS 本地片库。
 */
@Entry
@Component
struct LocalCopiesPage {
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('averaUserName') @Watch('syncAdmin') accountName: string = '';
  @StorageProp('averaIsAdmin') @Watch('syncAdmin') adminRole: boolean = false;

  @State isAdminNow: boolean = false;
  @State activeTab: string = 'copies'; // 'copies' | 'downloads'
  @State pageVisible: boolean = true;
  @StorageProp('appBg') appInBackground: boolean = false;

  private navStack: NavPathStack = new NavPathStack();

  private syncAdmin(): void {
    this.isAdminNow = Store.I.me !== undefined && Store.I.isAdmin();
  }

  aboutToAppear(): void {
    this.syncAdmin();
    this.pageVisible = true;
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
    this.syncAdmin();
    this.pageVisible = true;
  }

  onPageHide(): void {
    this.pageVisible = false;
  }

  private barH(): number {
    return this.topInset + 46;
  }

  @Builder
  TitleBar() {
    Column() {
      Row({ space: 8 }) {
        GlassBack({
          mat: true,
          onTap: () => {
            router.back();
          }
        })
        PageTitle({ text: this.activeTab === 'downloads' ? '下载中心' : '本地保存', fs: 18 })
        Blank()
        Row({ space: 2 }) {
          Text('本地保存')
            .fontSize(12)
            .fontWeight(this.activeTab === 'copies' ? FontWeight.Bold : FontWeight.Normal)
            .fontColor(this.activeTab === 'copies' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(this.activeTab === 'copies' ? Theme.ACCENT : Color.Transparent)
            .borderRadius(9)
            .onClick(() => { this.activeTab = 'copies'; })
          Text('下载中心')
            .fontSize(12)
            .fontWeight(this.activeTab === 'downloads' ? FontWeight.Bold : FontWeight.Normal)
            .fontColor(this.activeTab === 'downloads' ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .backgroundColor(this.activeTab === 'downloads' ? Theme.ACCENT : Color.Transparent)
            .borderRadius(9)
            .onClick(() => { this.activeTab = 'downloads'; })
        }
        .padding(3)
        .backgroundColor(Theme.CARD)
        .borderRadius(11)
        .border({ width: 0.75, color: Theme.STROKE })
      }
      .height(46)
      .alignItems(VerticalAlign.Center)
      .width('100%')
      .padding({ left: 6, right: Theme.PAGE_PAD })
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

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()

        Scroll() {
          Column({ space: Theme.G_S }) {
            Blank().height(this.barH() + 4)

            if (this.isAdminNow) {
              if (this.activeTab === 'downloads') {
                DownloadsCenterCard()
              } else {
                LocalCopiesManageCard({
                  hostVisible: this.pageVisible && !this.appInBackground,
                  standalone: true
                })
              }
            } else {
              Column({ space: Theme.G_XS }) {
                Text('仅管理员可管理本地保存')
                  .fontSize(Theme.T_BODY)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                  .width('100%')
                Text('本地保存用于将服务端网盘片源复制到电脑或 NAS 的本地片库，与手机离线下载分开，需管理员权限操作。')
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
              }
              .width('100%')
              .padding(Theme.G_M)
              .backgroundColor(Theme.CARD)
              .borderRadius(Theme.R_CARD)
              .border({ width: 1, color: Theme.STROKE })
            }
          }
          .width('100%')
          .padding({
            left: Theme.PAGE_PAD,
            right: Theme.PAGE_PAD,
            bottom: Theme.pageBottomSafe() + 16
          })
          .constraintSize({ minHeight: '100%' })
          .justifyContent(FlexAlign.Start)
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
