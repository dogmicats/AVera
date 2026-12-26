import { promptAction, router } from '@kit.ArkUI';
import { ApiClient, SessionItem, UserMeInfo } from '../common/ApiClient';
import { Haptics } from '../common/Haptics';
import { NavBarWatch } from '../common/NavBarWatch';
import { setPageFullScreen } from '../common/PageFullscreen';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { GlassBack, PageTitle } from '../view/GlassKit';
import { SettingsAmbientGlow, SettingsIconTile, SettingsRowDivider, SettingsSectionTitle } from '../view/SettingsKit';

/**
 * 个人账号与在线设备中心（DESIGN_CLIENTS_PARITY.md §4.2.1）。
 *
 * 面向全部登录用户（管理员与普通成员通用）：
 *  - 查看当前身份、授权媒体库与能力边界；
 *  - 自助修改显示昵称与头像地址（PUT /api/v1/users/me/profile）；
 *  - 自助修改密码并保留当前会话（POST /api/v1/users/me/password）；
 *  - 查看并一键下线名下在线设备（GET /api/v1/auth/sessions + DELETE）；
 *  - 切换账号 / 退出登录返回 Emby 头像选人页。
 */
@Entry
@Component
struct AccountProfilePage {
  @State me: UserMeInfo | undefined = undefined;
  @State sessions: SessionItem[] = [];
  @State loading: boolean = true;
  @State draftDisplayName: string = '';
  @State draftAvatarUrl: string = '';
  @State savingProfile: boolean = false;
  @State oldPassword: string = '';
  @State newPassword: string = '';
  @State confirmPassword: string = '';
  @State savingPass: boolean = false;
  @State switching: boolean = false;
  @State editProfileOpen: boolean = false;
  @State editPassOpen: boolean = false;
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
    try {
      const m: UserMeInfo = await ApiClient.getAuthMe();
      this.me = m;
      this.draftDisplayName = m.display_name;
      this.draftAvatarUrl = m.avatar_url;
      Store.I.applyMe({
        user_id: m.user_id,
        username: m.username,
        display_name: m.display_name,
        avatar_url: m.avatar_url,
        role: m.role,
        can_download: m.can_download,
        can_use_ai: m.can_use_ai,
        ai_daily_budget_usd: m.ai_daily_budget_usd,
        can_cast: m.can_cast,
        can_edit_meta: m.can_edit_meta,
        max_concurrent_sessions: m.max_concurrent_sessions,
        allowed_library_ids: m.allowed_library_ids,
        local_scope: m.local_scope
      });
    } catch (_err) {
      this.toast('读取账号信息失败，请检查网络连接');
    }
    try {
      const all: SessionItem[] = await ApiClient.listMySessions();
      const mine: SessionItem[] = [];
      const uid: number = this.me !== undefined ? this.me.user_id : 0;
      for (let i = 0; i < all.length; i++) {
        if (all[i].revoked_at.length === 0 && (uid === 0 || all[i].user_id === uid)) {
          mine.push(all[i]);
        }
      }
      this.sessions = mine;
    } catch (_ignored) {
      this.sessions = [];
    }
    this.loading = false;
  }

  private async saveProfile(): Promise<void> {
    if (this.savingProfile) {
      return;
    }
    this.savingProfile = true;
    try {
      await ApiClient.updateMyProfile(this.draftDisplayName.trim(), this.draftAvatarUrl.trim());
      Haptics.tap();
      this.editProfileOpen = false;
      this.toast('个人资料已更新');
      await this.load();
    } catch (_err) {
      this.toast('更新资料失败，请检查头像地址格式（需 http(s):// 或站内路径）');
    }
    this.savingProfile = false;
  }

  private async changePassword(): Promise<void> {
    if (this.savingPass) {
      return;
    }
    if (this.oldPassword.length === 0 || this.newPassword.length < 6) {
      this.toast('请填写原密码，且新密码不少于 6 位');
      return;
    }
    if (this.newPassword !== this.confirmPassword) {
      this.toast('两次输入的新密码不一致');
      return;
    }
    this.savingPass = true;
    try {
      await ApiClient.changeMyPassword(this.oldPassword, this.newPassword);
      Haptics.tap();
      this.oldPassword = '';
      this.newPassword = '';
      this.confirmPassword = '';
      this.editPassOpen = false;
      this.toast('密码已修改，其他旧设备会话已自动失效');
      await this.load();
    } catch (_err) {
      this.toast('改密失败：请确认原密码正确');
    }
    this.savingPass = false;
  }

  private async kickSession(s: SessionItem): Promise<void> {
    try {
      await ApiClient.revokeSession(s.session_ref);
      Haptics.tap();
      this.toast(`已下线设备 ${s.device_name}`);
      await this.load();
    } catch (_err) {
      this.toast('下线设备失败');
    }
  }

  private async logoutAndSwitch(): Promise<void> {
    if (this.switching) {
      return;
    }
    this.switching = true;
    Haptics.tap();
    let switched: boolean = false;
    try {
      try {
        await ApiClient.logout();
      } catch (_ignored) {
        // 远端注销失败不阻断本机退出切换
      }
      await Store.I.clearAuthForSwitch();
      router.clear();
      NavBarWatch.reset();
      await router.replaceUrl({ url: 'pages/SettingsConnectionPage' });
      switched = true;
    } catch (_err) {
      this.toast('退出登录失败，请重试');
    } finally {
      if (!switched) {
        this.switching = false;
      }
    }
  }

  private initialChar(): string {
    const s: string = this.me !== undefined ? (this.me.display_name || this.me.username) : 'A';
    return s.length > 0 ? s.substring(0, 1).toUpperCase() : 'A';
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
        PageTitle({ text: '账号与在线设备', fs: 18 })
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

  private titleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.TitleBar();
      },
      height: this.barH()
    };
  }

  @Builder
  CapPill(label: string, on: boolean) {
    Text(label)
      .fontSize(10.5)
      .fontColor(on ? '#8EE6B4' : Theme.TEXT_FAINT)
      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
      .backgroundColor(on ? '#1E45B075' : '#12FFFFFF')
      .borderRadius(Theme.R_PILL)
      .margin({ right: 6, bottom: 6 })
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()

        Scroll() {
          Column({ space: 14 }) {
            Column().height(this.barH() + 6)

            if (this.me !== undefined) {
              // 身份与能力概览卡
              Column({ space: 12 }) {
                Row({ space: 12 }) {
                  Stack({ alignContent: Alignment.Center }) {
                    if (this.me.avatar_url.length > 0) {
                      Image(this.me.avatar_url.startsWith('/') ? `${Store.I.user}${this.me.avatar_url}` : this.me.avatar_url)
                        .width(54)
                        .height(54)
                        .borderRadius(27)
                        .objectFit(ImageFit.Cover)
                    } else {
                      Text(this.initialChar())
                        .fontSize(22)
                        .fontWeight(FontWeight.Bold)
                        .fontColor(Theme.ON_ACCENT)
                    }
                  }
                  .width(54)
                  .height(54)
                  .borderRadius(27)
                  .backgroundColor(Theme.ACCENT)

                  Column({ space: 3 }) {
                    Row({ space: 6 }) {
                      Text(this.me.display_name || this.me.username)
                        .fontSize(16)
                        .fontWeight(FontWeight.Bold)
                        .fontColor(Theme.TEXT)
                      Text(this.me.role === 'admin' ? '管理员' : '成员')
                        .fontSize(10)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(this.me.role === 'admin' ? Theme.ON_ACCENT : Theme.ACCENT_INK)
                        .padding({ left: 7, right: 7, top: 2, bottom: 2 })
                        .backgroundColor(this.me.role === 'admin' ? Theme.ACCENT : Theme.accentAlpha(0.18))
                        .borderRadius(Theme.R_PILL)
                    }
                    Text(`@${this.me.username} · ${this.me.allowed_library_ids === null ? '全部媒体库可见' : `已授权 ${this.me.allowed_library_ids.length} 个媒体库`}`)
                      .fontSize(11.5)
                      .fontColor(Theme.TEXT_DIM)
                  }
                  .alignItems(HorizontalAlign.Start)
                  .layoutWeight(1)
                }
                .width('100%')

                Flex({ wrap: FlexWrap.Wrap }) {
                  this.CapPill(this.me.can_download ? '允许离线下载' : '禁止下载', this.me.can_download)
                  this.CapPill(this.me.can_use_ai ? '允许 AI 助手' : '禁止 AI', this.me.can_use_ai)
                  this.CapPill(this.me.can_cast ? '允许投屏' : '禁止投屏', this.me.can_cast)
                  this.CapPill(this.me.can_edit_meta ? '可改元数据' : '只读元数据', this.me.can_edit_meta)
                  if (this.me.ai_daily_budget_usd !== null) {
                    this.CapPill(`AI 日限 $${this.me.ai_daily_budget_usd.toFixed(2)}`, true)
                  }
                  if (this.me.max_concurrent_sessions > 0) {
                    this.CapPill(`最多 ${this.me.max_concurrent_sessions} 台并发`, true)
                  }
                }
                .width('100%')
              }
              .width('100%')
              .padding(14)
              .backgroundColor(Theme.CARD)
              .linearGradient({
                angle: 135,
                colors: [[Theme.accentAlpha(0.14), 0.0], ['#00000000', 0.65]]
              })
              .border({ width: 0.75, color: Theme.inkAlpha(0.32) })
              .borderRadius(18)
            }

            // 资料与安全（默认折叠为干净设置行，点开再编辑，告别一进门满屏黑框）
            Column({ space: 8 }) {
              SettingsSectionTitle({ title: '资料与安全' })
              Column() {
                // 行 1：修改昵称与头像
                Row({ space: 12 }) {
                  SettingsIconTile({ icon: $r('sys.symbol.person'), tileSize: 34, iconSize: 16 })
                  Column({ space: 2 }) {
                    Text('昵称与头像')
                      .fontSize(14.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.TEXT)
                    Text(this.draftDisplayName.length > 0 ? this.draftDisplayName : '点击设置显示昵称与头像')
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                      .maxLines(1)
                      .textOverflow({ overflow: TextOverflow.Ellipsis })
                  }
                  .alignItems(HorizontalAlign.Start)
                  .layoutWeight(1)

                  SymbolGlyph(this.editProfileOpen ? $r('sys.symbol.chevron_up') : $r('sys.symbol.chevron_down'))
                    .fontSize(13)
                    .fontColor([Theme.TEXT_FAINT])
                }
                .width('100%')
                .padding({ left: 14, right: 14, top: 12, bottom: 12 })
                .onClick(() => {
                  this.editProfileOpen = !this.editProfileOpen;
                  if (this.editProfileOpen) {
                    this.editPassOpen = false;
                  }
                })

                if (this.editProfileOpen) {
                  Column({ space: 10 }) {
                    TextInput({ text: this.draftDisplayName, placeholder: '显示昵称' })
                      .height(40)
                      .backgroundColor('#141114')
                      .border({ width: 0.75, color: Theme.STROKE })
                      .borderRadius(12)
                      .fontColor(Theme.TEXT)
                      .fontSize(13)
                      .placeholderColor(Theme.TEXT_FAINT)
                      .onChange((v: string) => {
                        this.draftDisplayName = v;
                      })
                    TextInput({ text: this.draftAvatarUrl, placeholder: '头像地址（留空则显示首字母徽章）' })
                      .height(40)
                      .backgroundColor('#141114')
                      .border({ width: 0.75, color: Theme.STROKE })
                      .borderRadius(12)
                      .fontColor(Theme.TEXT)
                      .fontSize(12.5)
                      .placeholderColor(Theme.TEXT_FAINT)
                      .onChange((v: string) => {
                        this.draftAvatarUrl = v;
                      })
                    Button(this.savingProfile ? '保存中…' : '保存资料')
                      .width('100%')
                      .height(38)
                      .backgroundColor(Theme.accentAlpha(0.20))
                      .border({ width: 0.75, color: Theme.inkAlpha(0.45) })
                      .borderRadius(Theme.R_PILL)
                      .fontColor(Theme.ACCENT_INK)
                      .fontSize(13)
                      .fontWeight(FontWeight.Medium)
                      .enabled(!this.savingProfile)
                      .onClick(() => {
                        this.saveProfile();
                      })
                  }
                  .width('100%')
                  .padding({ left: 14, right: 14, bottom: 14 })
                }

                SettingsRowDivider({ indent: 60 })

                // 行 2：修改登录密码
                Row({ space: 12 }) {
                  SettingsIconTile({ icon: $r('sys.symbol.slider_horizontal_2'), tileSize: 34, iconSize: 16 })
                  Column({ space: 2 }) {
                    Text('修改登录密码')
                      .fontSize(14.5)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.TEXT)
                    Text('修改后其他设备需重新登录')
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                  }
                  .alignItems(HorizontalAlign.Start)
                  .layoutWeight(1)

                  SymbolGlyph(this.editPassOpen ? $r('sys.symbol.chevron_up') : $r('sys.symbol.chevron_down'))
                    .fontSize(13)
                    .fontColor([Theme.TEXT_FAINT])
                }
                .width('100%')
                .padding({ left: 14, right: 14, top: 12, bottom: 12 })
                .onClick(() => {
                  this.editPassOpen = !this.editPassOpen;
                  if (this.editPassOpen) {
                    this.editProfileOpen = false;
                  }
                })

                if (this.editPassOpen) {
                  Column({ space: 10 }) {
                    TextInput({ text: this.oldPassword, placeholder: '当前密码' })
                      .type(InputType.Password)
                      .height(40)
                      .backgroundColor('#141114')
                      .border({ width: 0.75, color: Theme.STROKE })
                      .borderRadius(12)
                      .fontColor(Theme.TEXT)
                      .fontSize(13)
                      .placeholderColor(Theme.TEXT_FAINT)
                      .onChange((v: string) => {
                        this.oldPassword = v;
                      })
                    TextInput({ text: this.newPassword, placeholder: '新密码（至少 6 位）' })
                      .type(InputType.Password)
                      .height(40)
                      .backgroundColor('#141114')
                      .border({ width: 0.75, color: Theme.STROKE })
                      .borderRadius(12)
                      .fontColor(Theme.TEXT)
                      .fontSize(13)
                      .placeholderColor(Theme.TEXT_FAINT)
                      .onChange((v: string) => {
                        this.newPassword = v;
                      })
                    TextInput({ text: this.confirmPassword, placeholder: '确认新密码' })
                      .type(InputType.Password)
                      .height(40)
                      .backgroundColor('#141114')
                      .border({ width: 0.75, color: Theme.STROKE })
                      .borderRadius(12)
                      .fontColor(Theme.TEXT)
                      .fontSize(13)
                      .placeholderColor(Theme.TEXT_FAINT)
                      .onChange((v: string) => {
                        this.confirmPassword = v;
                      })
                    Button(this.savingPass ? '提交中…' : '更新登录密码')
                      .width('100%')
                      .height(38)
                      .backgroundColor(Theme.CARD_HI)
                      .border({ width: 0.75, color: Theme.STROKE_HI })
                      .borderRadius(Theme.R_PILL)
                      .fontColor(Theme.TEXT)
                      .fontSize(13)
                      .enabled(!this.savingPass)
                      .onClick(() => {
                        this.changePassword();
                      })
                  }
                  .width('100%')
                  .padding({ left: 14, right: 14, bottom: 14 })
                }
              }
              .width('100%')
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE })
              .borderRadius(18)
              .clip(true)
            }
            .width('100%')

            // 我的在线设备
            Column({ space: 10 }) {
              SettingsSectionTitle({ title: '我的在线设备', hint: `${this.sessions.length} 台` })
              Column() {
                if (this.sessions.length === 0) {
                  Text(this.loading ? '正在加载在线设备…' : '暂无活跃会话记录')
                    .fontSize(12)
                    .fontColor(Theme.TEXT_FAINT)
                    .width('100%')
                    .padding(16)
                    .textAlign(TextAlign.Center)
                } else {
                  ForEach(this.sessions, (s: SessionItem, idx: number) => {
                    Column() {
                      if (idx > 0) {
                        SettingsRowDivider({ indent: 14 })
                      }
                      Row({ space: 10 }) {
                        Column({ space: 3 }) {
                          Text(s.device_name)
                            .fontSize(13.5)
                            .fontWeight(FontWeight.Medium)
                            .fontColor(Theme.TEXT)
                          Text(`${s.device_type || 'client'} · ${s.ip || 'LAN'} · ${s.last_seen_at.length >= 16 ? s.last_seen_at.substring(5, 16) : s.created_at.substring(5, 16)}`)
                            .fontSize(10.5)
                            .fontColor(Theme.TEXT_FAINT)
                            .fontFeature('"tnum" 1')
                        }
                        .alignItems(HorizontalAlign.Start)
                        .layoutWeight(1)

                        Text('下线')
                          .fontSize(11.5)
                          .fontColor(Theme.DANGER)
                          .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                          .backgroundColor('#1EFF5A5A')
                          .borderRadius(Theme.R_PILL)
                          .onClick(() => {
                            this.kickSession(s);
                          })
                      }
                      .width('100%')
                      .padding({ left: 14, right: 14, top: 11, bottom: 11 })
                      .alignItems(VerticalAlign.Center)
                    }
                  }, (s: SessionItem) => `mys-${s.session_ref}-${s.last_seen_at}`)
                }
              }
              .width('100%')
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE })
              .borderRadius(16)
              .clip(true)
            }
            .width('100%')

            // 切换账号 / 退出登录
            Row({ space: 10 }) {
              Button('切换账号')
                .layoutWeight(1)
                .height(42)
                .backgroundColor(Theme.CARD_HI)
                .border({ width: 0.75, color: Theme.STROKE_HI })
                .borderRadius(21)
                .fontColor(Theme.TEXT)
                .fontSize(13.5)
                .fontWeight(FontWeight.Medium)
                .enabled(!this.switching)
                .onClick(() => {
                  router.pushUrl({ url: 'pages/SettingsConnectionPage', params: { step: 'sign_in' } });
                })
              Button(this.switching ? '正在退出…' : '退出登录')
                .layoutWeight(1)
                .height(42)
                .backgroundColor('#22FF5A5A')
                .border({ width: 0.75, color: '#48FF5A5A' })
                .borderRadius(21)
                .fontColor(Theme.DANGER)
                .fontSize(13.5)
                .fontWeight(FontWeight.Medium)
                .enabled(!this.switching)
                .onClick(() => {
                  this.logoutAndSwitch();
                })
            }
            .width('100%')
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
