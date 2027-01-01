import { router } from '@kit.ArkUI';
import { bundleManager } from '@kit.AbilityKit';
import { BusinessError } from '@kit.BasicServicesKit';
import { httpGet } from '../common/Http';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { TonightLauncher } from '../view/Tonight';
import { StatsInfo } from '../common/Types';
import { AppConfig } from '../common/AppConfig';
import { UpdateWatch } from '../common/UpdateWatch';
import { NavBarWatch } from '../common/NavBarWatch';
import { refreshAiStatus } from '../common/ChaptersApi';
import { GlassBox, PageTitle } from '../view/GlassKit';
import { CaretakerDigestCard } from '../view/CaretakerDigestCard';
import { SettingsAmbientGlow, SettingsChevron, SettingsIconTile, SettingsRowDivider } from '../view/SettingsKit';

@Component
export struct ProfileTab {
  @Prop @Watch('onRefresh') refreshKey: number = 0;
  /** 顶部状态栏高度（真全屏下顶栏要让出这么多，见 Index.readInsets）。 */
  @StorageProp('amaneTopInset') topInset: number = 30;
  @State stats: StatsInfo = { favorites: 0, history: 0, finished: 0, library_items: 0 };
  @State serverHost: string = '';
  @State appVersion: string = '';
  /**
   * 静默检测结果（`common/UpdateWatch.ets` 写，这里只读）。
   * 两个红点分别代表：客户端有新包 / 服务端有新版本。
   */
  @StorageProp('update_dot_client') dotClient: boolean = false;
  @StorageProp('update_dot_server') dotServer: boolean = false;
  @StorageProp('update_ver_client') verClient: string = '';
  @StorageProp('update_ver_server') verServer: string = '';
  /** AI API 全局实时配置状态（由 ChaptersApi.syncAiStatusStorage 写入，从配置页返回立即刷新）。 */
  @StorageProp('amaneAiKnown') aiKnown: boolean = false;
  @StorageProp('amaneAiConfigured') aiConfigured: boolean = false;
  @StorageProp('amaneAiPaused') aiPaused: boolean = false;
  @StorageProp('amaneAiModel') aiModel: string = '';
  /** Emby 级多用户 RBAC 实时状态（由 Store.applyMe 同步写入）。 */
  @StorageProp('averaDisplayName') displayName: string = '';
  @StorageProp('averaUserName') userName: string = '';
  @StorageProp('averaIsAdmin') isAdmin: boolean = true;
  @StorageProp('averaCanDownload') canDownload: boolean = true;
  /** 导航栈（五十七改）：整页套 Navigation 只为拿到标题栏这个材质落点。 */
  private navStack: NavPathStack = new NavPathStack();
  private sc: Scroller = new Scroller();

  /** 版本号从包信息读，别手写，省得发版忘了改。 */
  private readVersion(): string {
    try {
      const info = bundleManager.getBundleInfoForSelfSync(bundleManager.BundleFlag.GET_BUNDLE_INFO_DEFAULT);
      return info.versionName;
    } catch (error) {
      const e = error as BusinessError;
      console.error(`[amane] version: ${e.code} ${e.message}`);
      return AppConfig.APP_VERSION;
    }
  }

  /** 短版本号（去掉 `-dev-fe-...` 后缀，放在身份卡胶囊里更利落）。 */
  private shortVer(): string {
    const raw: string = this.appVersion.length > 0 ? this.appVersion : AppConfig.APP_VERSION;
    const dash: number = raw.indexOf('-');
    const clean: string = dash > 0 ? raw.substring(0, dash) : raw;
    const parts: string[] = clean.split('.');
    if (parts.length >= 3) {
      return `v${parts[0]}.${parts[1]}.${parts[2]}`;
    }
    return `v${clean}`;
  }

  aboutToAppear(): void {
    this.appVersion = this.readVersion();
    this.load();
  }

  onRefresh(): void {
    this.load();
  }

  private statsSeq: number = 0;

  private async load(): Promise<void> {
    const seq: number = ++this.statsSeq;
    const session = Store.I.captureSession();
    this.serverHost = Store.I.amane.replace('http://', '').replace('https://', '');
    if (Store.I.canUseAi()) { refreshAiStatus().catch(() => {}); }
    try {
      const text: string = await httpGet(`${Store.I.user}/api/user/stats`, Store.I.token);
      if (seq === this.statsSeq && Store.I.isSessionCurrent(session)) {
        this.stats = JSON.parse(text) as StatsInfo;
      }
    } catch (err) {
      const e = err as BusinessError;
      console.error(`[amane] stats: ${e.code} ${e.message}`);
    }
  }

  private aiRowDesc(): string {
    if (!this.aiKnown) {
      return '配置大模型 API，解锁 AI 搜片与剧情拆解';
    }
    if (this.aiConfigured) {
      if (this.aiPaused) {
        return `已配置 ${this.aiModel.length > 0 ? this.aiModel : 'LLM'} · 当前处于暂停状态`;
      }
      return this.aiModel.length > 0 ? `已连接 · ${this.aiModel}` : '已连接 · AI 搜片与剧情拆解就绪';
    }
    return '未配置将使用基础搜索 · 配置 API 开启 AI 搜片';
  }

  private aiRowBadge(): string {
    if (!this.aiKnown) {
      return '';
    }
    if (this.aiConfigured) {
      return this.aiPaused ? '已暂停' : '已配置';
    }
    return '未配置';
  }

  /** 顶部双区身份连接卡：上半点进「账号与设备」，下半连接条直达「服务器与连接」，绝不绕路。 */
  @Builder
  IdentityCard() {
    Column() {
      // 上半区：个人身份 → 账号与设备
      Row({ space: 12 }) {
        Image($r('app.media.startIcon'))
          .width(46)
          .height(46)
          .borderRadius(13)
          .objectFit(ImageFit.Contain)
          .backgroundColor(Theme.accentAlpha(0.10))
          .border({ width: 0.75, color: Theme.inkAlpha(0.32) })

        Column({ space: 3 }) {
          Row({ space: 6 }) {
            Text(this.displayName.length > 0 ? this.displayName : 'AVera 私人影院')
              .fontSize(16)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
            if (this.userName.length > 0) {
              Text(this.isAdmin ? '管理员' : '成员')
                .fontSize(9.5)
                .fontWeight(FontWeight.Medium)
                .fontColor(this.isAdmin ? Theme.ON_ACCENT : Theme.ACCENT_INK)
                .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
                .backgroundColor(this.isAdmin ? Theme.ACCENT : Theme.accentAlpha(0.18))
                .borderRadius(Theme.R_PILL)
            }
          }
          .alignItems(VerticalAlign.Center)

          Text(this.userName.length > 0 ? `@${this.userName} · 账号资料、密码与在线设备` : '管理账号资料与在线设备')
            .fontSize(11)
            .fontColor(Theme.TEXT_FAINT)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)

        Row({ space: 3 }) {
          Text('账号')
            .fontSize(11)
            .fontColor(Theme.TEXT_DIM)
          SettingsChevron({ glyphSize: 12 })
        }
        .alignItems(VerticalAlign.Center)
      }
      .width('100%')
      .padding({ left: 14, right: 14, top: 14, bottom: 12 })
      .onClick(() => {
        router.pushUrl({ url: 'pages/AccountProfilePage' });
      })

      SettingsRowDivider({ indent: 14 })

      // 下半区：当前服务器状态条 → 服务器与连接
      Row({ space: 8 }) {
        Row()
          .width(7)
          .height(7)
          .borderRadius(3.5)
          .backgroundColor(Store.I.onWan ? '#F4C97E' : '#45B075')
        Text(`${Store.I.onWan ? '外网已连接' : '局域网已连接'} · ${this.serverHost}`)
          .fontSize(11.5)
          .fontColor(Theme.TEXT_DIM)
          .fontFeature('"tnum" 1')
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)
        Row({ space: 3 }) {
          Text('连接与切服')
            .fontSize(11)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ACCENT_INK)
          SettingsChevron({ glyphSize: 11 })
        }
        .alignItems(VerticalAlign.Center)
        .padding({ left: 9, right: 7, top: 4, bottom: 4 })
        .backgroundColor(Theme.accentAlpha(0.14))
        .border({ width: 0.5, color: Theme.inkAlpha(0.32) })
        .borderRadius(Theme.R_PILL)
      }
      .width('100%')
      .padding({ left: 14, right: 12, top: 10, bottom: 11 })
      .alignItems(VerticalAlign.Center)
      .onClick(() => {
        router.pushUrl({ url: 'pages/SettingsConnectionPage' });
      })
    }
    .width('100%')
    .backgroundColor(Theme.CARD)
    .linearGradient({
      angle: 135,
      colors: [[Theme.accentAlpha(0.12), 0.0], ['#00000000', 0.65]]
    })
    .borderRadius(18)
    .border({ width: 0.75, color: Theme.STROKE })
    .clip(true)
  }

  /** 高频 Bento 双磁贴（观看记录 / 稍后再看）。 */
  @Builder
  BentoTile(icon: Resource, kind: string, title: string, action: () => void) {
    Column({ space: 12 }) {
      Row() {
        SettingsIconTile({ icon: icon, tileSize: 36, iconSize: 17 })
        Blank()
        SettingsChevron({ glyphSize: 13 })
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      Column({ space: 3 }) {
        Text(title)
          .fontSize(14)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .maxLines(1)
        Text(kind === 'fav' ? `${this.stats.favorites} 部` : (kind === 'history' ? `${this.stats.history} 条` : '想看清单'))
          .fontSize(11)
          .fontColor(Theme.TEXT_FAINT)
          .fontFeature('"tnum" 1')
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      .alignItems(HorizontalAlign.Start)
      .width('100%')
    }
    .layoutWeight(1)
    .padding({ left: 14, right: 14, top: 14, bottom: 14 })
    .backgroundColor(Theme.CARD)
    .linearGradient({
      angle: 145,
      colors: [[Theme.accentAlpha(0.08), 0.0], ['#00000000', 0.62]]
    })
    .borderRadius(18)
    .border({ width: 0.75, color: Theme.STROKE })
    .onClick(() => {
      action();
    })
  }

  /** 分组黑曜石卡内的单行菜单。showUpdateDot 只传常量 true/false，红点状态在内部直读 this.dot* 保证响应。 */
  @Builder
  GroupRow(icon: Resource, title: string, desc: string, badge: string, action: () => void, showUpdateDot: boolean = false) {
    Row({ space: 12 }) {
      SettingsIconTile({ icon: icon, tileSize: 36, iconSize: 17 })
      Column({ space: 2 }) {
        Row({ space: 6 }) {
          Text(title)
            .fontSize(14.5)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
          if (showUpdateDot && (this.dotClient || this.dotServer)) {
            Row({ space: 3 }) {
              if (this.dotClient) {
                this.Dot(7, '#FF453A')
              }
              if (this.dotServer) {
                this.Dot(6.5, '#FF9F0A')
              }
            }
          }
        }
        .alignItems(VerticalAlign.Center)
        Text(desc)
          .fontSize(11)
          .fontColor(Theme.TEXT_FAINT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
      }
      .alignItems(HorizontalAlign.Start)
      .layoutWeight(1)

      if (showUpdateDot && (this.dotClient || this.dotServer)) {
        Text('有新版本')
          .fontSize(10.5)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.ACCENT_INK)
          .padding({ left: 8, right: 8, top: 2.5, bottom: 2.5 })
          .backgroundColor(Theme.accentAlpha(0.18))
          .border({ width: 0.5, color: Theme.inkAlpha(0.42) })
          .borderRadius(Theme.R_PILL)
          .margin({ right: 2 })
      } else if (badge.length > 0) {
        Text(badge)
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.ACCENT_INK)
          .margin({ right: 2 })
      }
      SettingsChevron({ glyphSize: 13 })
    }
    .width('100%')
    .padding({ left: 14, right: 14, top: 12, bottom: 12 })
    .onClick(() => {
      action();
    })
  }

  @Builder
  Dot(size: number, color: string) {
    Row()
      .width(size)
      .height(size)
      .borderRadius(size / 2)
      .backgroundColor(color)
      .shadow({ radius: 6, color: color, offsetX: 0, offsetY: 0 })
  }

  /** 「我的」右上角的更新入口：仅检测到更新时出现。 */
  @Builder
  UpdateEntry() {
    Row({ space: 6 }) {
      Text('更新')
        .fontSize(12)
        .fontWeight(FontWeight.Medium)
        .fontColor(Theme.TEXT)
      Row({ space: 3 }) {
        if (this.dotClient) {
          this.Dot(7, '#FF453A')
        }
        if (this.dotServer) {
          this.Dot(6, '#FF9F0A')
        }
      }
    }
    .padding({ left: 12, right: 12, top: 7, bottom: 7 })
    .backgroundBlurStyle(BlurStyle.COMPONENT_THICK)
    .backgroundColor('#1AFFFFFF')
    .borderRadius(Theme.R_PILL)
    .border({ width: 0.75, color: '#2EFFFFFF' })
    .bindMenu([
      {
        value: this.verClient.length > 0 ? `去更新（${this.verClient}）` : '去更新',
        action: () => {
          router.pushUrl({ url: 'pages/UpdatePage' });
        }
      },
      {
        value: this.verServer.length > 0 ? `服务端新版 ${this.verServer}，看说明` : '看更新说明',
        action: () => {
          router.pushUrl({ url: 'pages/UpdatePage' });
        }
      },
      {
        value: '本次更新不提醒',
        action: () => {
          UpdateWatch.mute();
        }
      }
    ])
  }

  @Builder
  Header() {
    Row({ space: 8 }) {
      GlassBox({ radius: 23, padH: 15, padV: 9, mat: true }) {
        PageTitle({ text: '我的' })
      }
      Blank()
      TonightLauncher()
      if (this.dotClient || this.dotServer) {
        this.UpdateEntry()
      }
    }
    .width('100%')
    .height(46)
    .alignItems(VerticalAlign.Center)
  }

  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleShell();
      },
      height: this.barH()
    };
  }

  @Builder
  TitleShell() {
    Column() {
      this.Header()
    }
    .width('100%')
    .height('100%')
    .padding({ top: this.topInset + 8, left: Theme.PAGE_PAD, right: Theme.PAGE_PAD })
  }

  private barH(): number {
    return this.topInset + 62;
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()

        Scroll(this.sc) {
          Column({ space: 14 }) {
            Blank().height(this.barH() + 14)

            // 私人影院身份卡
            this.IdentityCard()

            // 高频三连入口：我的收藏 + 观看记录 + 稍后再看
            Row({ space: 10 }) {
              this.BentoTile($r('sys.symbol.heart'), 'fav', '我的收藏', () => {
                router.pushUrl({ url: 'pages/FavoritesPage' });
              })
              this.BentoTile($r('sys.symbol.arrow_counterclockwise_clock'), 'history', '观看记录', () => {
                router.pushUrl({ url: 'pages/HistoryPage' });
              })
              this.BentoTile($r('sys.symbol.bookmark'), 'later', '稍后再看', () => {
                router.pushUrl({ url: 'pages/WatchLaterPage' });
              })
            }
            .width('100%')

            // 卡片 1：我的观影资产（纯粹个人内容，不混入系统设置）
            Column() {
              this.GroupRow(
                $r('sys.symbol.square_grid_2x2'),
                '我的内容',
                '统计、口味、星级榜单、评价与高光截帧',
                this.stats.favorites > 0 ? `${this.stats.favorites} 收藏` : '',
                () => {
                  router.pushUrl({ url: 'pages/MyContentPage' });
                }
              )
              SettingsRowDivider()
              this.GroupRow(
                $r('sys.symbol.bookmark'),
                '观影笔记与记忆',
                '检索保存过的片段、台词与清单',
                '',
                () => {
                  router.pushUrl({ url: 'pages/MyMemoriesPage' });
                }
              )
              if (AppConfig.ENABLE_SUBSCRIPTION_POOL) {
                SettingsRowDivider()
                this.GroupRow($r('sys.symbol.rectangle_stack'), '片库挑选', '待审新片 · 滑卡审片与资源核对', '', () => {
                  router.pushUrl({ url: 'pages/SubscriptionPoolPage' });
                })
              }
            }
            .width('100%')
            .backgroundColor(Theme.CARD)
            .borderRadius(18)
            .border({ width: 0.75, color: Theme.STROKE })
            .clip(true)

            // 卡片 2：离线与本地保存（与观影强相关的本地任务）
            if (this.canDownload || this.isAdmin) {
              Column() {
                if (this.canDownload) {
                  this.GroupRow($r('sys.symbol.download'), '离线缓存', '已缓存到本机的影片与空间上限', '', () => {
                    router.pushUrl({ url: 'pages/OfflinePage' });
                  })
                }
                if (this.isAdmin) {
                  if (this.canDownload) {
                    SettingsRowDivider()
                  }
                  this.GroupRow($r('sys.symbol.folder'), '本地保存', '网盘转存到 NAS 的进度与管理', '', () => {
                    router.pushUrl({ url: 'pages/LocalCopiesPage' });
                  })
                  if (AppConfig.ENABLE_CARETAKER) {
                    SettingsRowDivider()
                    this.GroupRow($r('sys.symbol.checkmark_shield'), '片库管家', '定时巡检、异常整理与维护记录', '', () => {
                      router.pushUrl({ url: 'pages/CaretakerPage' });
                    })
                  }
                }
              }
              .width('100%')
              .backgroundColor(Theme.CARD)
              .borderRadius(18)
              .border({ width: 0.75, color: Theme.STROKE })
              .clip(true)
            }

            // 卡片 3：唯一系统设置入口（所有连接、外观、播放、AI、空间、管理、更新与关于统一收口）
            Column() {
              this.GroupRow(
                $r('sys.symbol.gearshape'),
                '设置',
                '外观、播放、AI、空间、片库管理与更新',
                `${Theme.paletteOf(Theme.paletteKey).name} · ${this.shortVer()}`,
                () => {
                  router.pushUrl({ url: 'pages/SettingsPage' });
                },
                true
              )
            }
            .width('100%')
            .backgroundColor(Theme.CARD)
            .borderRadius(18)
            .border({ width: 0.75, color: Theme.STROKE })
            .clip(true)

            Blank().height(Theme.BOTTOM_SAFE)
          }
          .width('100%')
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: Theme.BOTTOM_SAFE })
          .constraintSize({ minHeight: '100%' })
          .justifyContent(FlexAlign.Start)
        }
        .width('100%')
        .height('100%')
        .scrollBar(BarState.Off)
        .edgeEffect(EdgeEffect.Spring)
        .onScroll((x: number, y: number) => {
          NavBarWatch.onOffset(this.sc.currentOffset().yOffset);
        })
      }
      .width('100%')
      .height('100%')
      .backgroundColor(Theme.BG)
    }
    .mode(NavigationMode.Stack)
    .hideBackButton(true)
    .hideToolBar(true)
    .title(this.titleConfig(), { barStyle: BarStyle.STACK })
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }
}
