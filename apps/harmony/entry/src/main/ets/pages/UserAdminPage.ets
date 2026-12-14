import { promptAction, router } from '@kit.ArkUI';
import {
  AdminUserItem, ApiClient, AuthPolicySettings, LanDiscoveryAdminStatus, SessionItem
} from '../common/ApiClient';
import { Haptics } from '../common/Haptics';
import { setPageFullScreen } from '../common/PageFullscreen';
import { Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { LibraryInfo } from '../common/Types';
import { GlassBack, GlassCapsule, PageTitle } from '../view/GlassKit';
import { SettingsAmbientGlow, SettingsRowDivider, SettingsSectionTitle } from '../view/SettingsKit';

interface CreateUserReq {
  username: string;
  password: string;
  display_name: string;
  role: string;
  hidden_on_login: boolean;
  can_download: boolean;
  can_use_ai: boolean;
  can_cast: boolean;
  can_edit_meta: boolean;
  max_concurrent_sessions: number;
  allowed_library_ids?: string[];
}

interface UpdateUserReq {
  role: string;
  hidden_on_login: boolean;
  allowed_library_ids: string[] | null;
  can_download: boolean;
  can_use_ai: boolean;
  can_cast: boolean;
  can_edit_meta: boolean;
  max_concurrent_sessions: number;
  ai_daily_budget_usd?: number | null;
}

interface LanDiscoveryPatchReq {
  enabled: boolean;
  server_name: string;
  share_wan_url: boolean;
  wan_url: string;
}

/**
 * 管理员多用户与工作台管理页（DESIGN_CLIENTS_PARITY.md §4.2.1 & §4.3.1）。
 *
 * 仅 `role === 'admin'` 可见与可操作，三段收口：
 *  1. 用户管理：新建用户、按库隔离勾选、下载/AI/投屏/元数据能力开关、AI 日预算、并发设备上限、隐藏登录开关、重置密码与启停删除；
 *  2. 全服在线设备：查看全服活跃账号与设备并一键强制踢下线；
 *  3. 安全与发现策略：外网自动隐藏用户列表、全局隐藏、并发超限策略 + 局域网 UDP 8781 / mDNS 自动发现实时状态与配置。
 */
@Entry
@Component
struct UserAdminPage {
  @State tab: string = 'users'; // users | sessions | policy
  @State loading: boolean = true;
  @State errMsg: string = '';
  @State users: AdminUserItem[] = [];
  @State sessions: SessionItem[] = [];
  @State authPolicy: AuthPolicySettings = {
    hide_users_on_wan: true,
    hide_all_public_users: false,
    session_limit_policy: 'evict_oldest'
  };
  @State lanStatus: LanDiscoveryAdminStatus | undefined = undefined;
  @State draftLanEnabled: boolean = true;
  @State draftServerName: string = '';
  @State draftShareWan: boolean = false;
  @State draftWanUrl: string = '';
  @State savingPolicy: boolean = false;

  // 新建用户表单
  @State createOpen: boolean = false;
  @State newUsername: string = '';
  @State newPassword: string = '';
  @State newDisplayName: string = '';
  @State newRole: string = 'viewer';
  @State newHidden: boolean = false;
  @State newAllLibs: boolean = true;
  @State newLibIds: string[] = [];
  @State newCanDl: boolean = true;
  @State newCanAi: boolean = true;
  @State newCanCast: boolean = true;
  @State newCanEdit: boolean = false;
  @State newMaxSess: number = 0;
  @State creating: boolean = false;

  // 行内权限编辑
  @State editUserId: number = -1;
  @State editRole: string = 'viewer';
  @State editHidden: boolean = false;
  @State editAllLibs: boolean = true;
  @State editLibIds: string[] = [];
  @State editCanDl: boolean = true;
  @State editCanAi: boolean = true;
  @State editCanCast: boolean = true;
  @State editCanEdit: boolean = false;
  @State editBudget: string = '';
  @State editMaxSess: number = 0;
  @State savingUser: boolean = false;

  // 行内重置密码
  @State resetUserId: number = -1;
  @State resetPass: string = '';
  @State resetRevoke: boolean = true;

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
      if (this.tab === 'users') {
        this.users = await ApiClient.listUsers();
      } else if (this.tab === 'sessions') {
        this.sessions = await ApiClient.listAdminSessions(true);
      } else {
        this.authPolicy = await ApiClient.getAuthSettings();
        const lan: LanDiscoveryAdminStatus = await ApiClient.getLanDiscoveryStatus();
        this.lanStatus = lan;
        this.draftLanEnabled = lan.config.enabled;
        this.draftServerName = lan.config.server_name;
        this.draftShareWan = lan.config.share_wan_url;
        this.draftWanUrl = lan.config.wan_url;
      }
    } catch (_err) {
      this.errMsg = '需要管理员权限才能访问多用户与工作台管理接口';
    }
    this.loading = false;
  }

  private toggleIdInList(list: string[], idStr: string): string[] {
    const next: string[] = list.slice();
    const idx: number = next.indexOf(idStr);
    if (idx >= 0) {
      next.splice(idx, 1);
    } else {
      next.push(idStr);
    }
    return next;
  }

  private openUserEditor(u: AdminUserItem): void {
    if (this.editUserId === u.id) {
      this.editUserId = -1;
      return;
    }
    this.resetUserId = -1;
    this.editUserId = u.id;
    this.editRole = u.role;
    this.editHidden = u.hidden_on_login;
    this.editAllLibs = u.allowed_library_ids === null;
    this.editLibIds = u.allowed_library_ids !== null ? u.allowed_library_ids.slice() : [];
    this.editCanDl = u.can_download;
    this.editCanAi = u.can_use_ai;
    this.editCanCast = u.can_cast;
    this.editCanEdit = u.can_edit_meta;
    this.editBudget = u.ai_daily_budget_usd !== null ? `${u.ai_daily_budget_usd}` : '';
    this.editMaxSess = u.max_concurrent_sessions;
  }

  private async submitCreateUser(): Promise<void> {
    const uname: string = this.newUsername.trim();
    if (uname.length === 0 || this.newPassword.length < 6) {
      this.toast('请输入用户名，且密码不少于 6 位');
      return;
    }
    this.creating = true;
    const body: CreateUserReq = {
      username: uname,
      password: this.newPassword,
      display_name: this.newDisplayName.trim(),
      role: this.newRole,
      hidden_on_login: this.newHidden,
      can_download: this.newCanDl,
      can_use_ai: this.newCanAi,
      can_cast: this.newCanCast,
      can_edit_meta: this.newCanEdit,
      max_concurrent_sessions: this.newMaxSess
    };
    if (!this.newAllLibs) {
      body.allowed_library_ids = this.newLibIds.slice();
    }
    try {
      await ApiClient.createUser(body);
      Haptics.tap();
      this.toast(`已创建用户 ${uname}`);
      this.createOpen = false;
      this.newUsername = '';
      this.newPassword = '';
      this.newDisplayName = '';
      this.newAllLibs = true;
      this.newLibIds = [];
      await this.load();
    } catch (_err) {
      this.toast('创建失败：用户名可能已存在或参数不合法');
    }
    this.creating = false;
  }

  private async saveUserPatch(u: AdminUserItem): Promise<void> {
    if (this.savingUser) {
      return;
    }
    this.savingUser = true;
    const patch: UpdateUserReq = {
      role: this.editRole,
      hidden_on_login: this.editHidden,
      allowed_library_ids: this.editAllLibs ? null : this.editLibIds.slice(),
      can_download: this.editCanDl,
      can_use_ai: this.editCanAi,
      can_cast: this.editCanCast,
      can_edit_meta: this.editCanEdit,
      max_concurrent_sessions: this.editMaxSess
    };
    const bTrim: string = this.editBudget.trim();
    if (bTrim.length === 0) {
      patch.ai_daily_budget_usd = null;
    } else {
      const num: number = Number(bTrim);
      if (isFinite(num) && num >= 0) {
        patch.ai_daily_budget_usd = num;
      }
    }
    try {
      await ApiClient.updateUser(u.id, patch);
      Haptics.tap();
      this.toast(`已更新 ${u.display_name} 的权限与分库边界`);
      this.editUserId = -1;
      await this.load();
    } catch (_err) {
      this.toast('保存用户配置失败（不能降级最后一个管理员）');
    }
    this.savingUser = false;
  }

  private async submitResetPassword(u: AdminUserItem): Promise<void> {
    if (this.resetPass.length < 6) {
      this.toast('新密码至少 6 位');
      return;
    }
    try {
      await ApiClient.resetUserPassword(u.id, this.resetPass, this.resetRevoke);
      Haptics.tap();
      this.toast(`已重置 ${u.username} 的密码`);
      this.resetUserId = -1;
      this.resetPass = '';
      await this.load();
    } catch (_err) {
      this.toast('重置密码失败');
    }
  }

  private async toggleDisableUser(u: AdminUserItem): Promise<void> {
    try {
      await ApiClient.disableUser(u.id, !u.is_disabled);
      Haptics.tap();
      this.toast(u.is_disabled ? `已启用 ${u.username}` : `已停用 ${u.username} 并回收其会话`);
      await this.load();
    } catch (_err) {
      this.toast('操作失败（不能停用最后一个管理员）');
    }
  }

  private async removeUser(u: AdminUserItem): Promise<void> {
    try {
      await ApiClient.deleteUser(u.id);
      Haptics.tap();
      this.toast(`已删除用户 ${u.username}`);
      await this.load();
    } catch (_err) {
      this.toast('删除失败（不能删除最后一个管理员）');
    }
  }

  private async kickSession(s: SessionItem): Promise<void> {
    try {
      await ApiClient.revokeSession(s.session_ref);
      Haptics.tap();
      this.toast(`已强制下线 ${s.display_name} · ${s.device_name}`);
      await this.load();
    } catch (_err) {
      this.toast('强制下线失败');
    }
  }

  private async saveAuthPolicy(): Promise<void> {
    if (this.savingPolicy) {
      return;
    }
    this.savingPolicy = true;
    try {
      const reqBody: AuthPolicySettings = {
        hide_users_on_wan: this.authPolicy.hide_users_on_wan,
        hide_all_public_users: this.authPolicy.hide_all_public_users,
        session_limit_policy: this.authPolicy.session_limit_policy
      };
      this.authPolicy = await ApiClient.updateAuthSettings(reqBody);
      Haptics.tap();
      this.toast('多用户登录安全策略已保存');
    } catch (_err) {
      this.toast('保存安全策略失败');
    }
    this.savingPolicy = false;
  }

  private async saveLanDiscovery(): Promise<void> {
    if (this.savingPolicy) {
      return;
    }
    this.savingPolicy = true;
    try {
      const lanPatch: LanDiscoveryPatchReq = {
        enabled: this.draftLanEnabled,
        server_name: this.draftServerName.trim(),
        share_wan_url: this.draftShareWan,
        wan_url: this.draftWanUrl.trim()
      };
      const st: LanDiscoveryAdminStatus = await ApiClient.updateLanDiscoveryConfig(lanPatch);
      this.lanStatus = st;
      Haptics.tap();
      this.toast('局域网发现配置已生效（无需重启）');
    } catch (_err) {
      this.toast('保存局域网发现配置失败，请核对外网地址格式');
    }
    this.savingPolicy = false;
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
        PageTitle({ text: '用户与工作台管理', fs: 18 })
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
  LibraryScopePicker(allLibs: boolean, picked: string[], onToggleAll: (v: boolean) => void, onPick: (id: string) => void) {
    Column({ space: 6 }) {
      Row() {
        Text('授权全部媒体库')
          .fontSize(12)
          .fontColor(Theme.TEXT_DIM)
        Blank()
        Toggle({ type: ToggleType.Switch, isOn: allLibs })
          .selectedColor(Theme.ACCENT)
          .onChange((v: boolean) => {
            onToggleAll(v);
          })
      }
      .width('100%')

      if (!allLibs && Store.I.libraries.length > 0) {
        Flex({ wrap: FlexWrap.Wrap }) {
          ForEach(Store.I.libraries, (lib: LibraryInfo) => {
            Text(lib.name)
              .fontSize(11)
              .fontColor(picked.indexOf(`${lib.id}`) >= 0 ? Theme.ON_ACCENT : Theme.TEXT_DIM)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .backgroundColor(picked.indexOf(`${lib.id}`) >= 0 ? Theme.ACCENT : '#14FFFFFF')
              .borderRadius(Theme.R_PILL)
              .margin({ right: 6, bottom: 6 })
              .onClick(() => {
                onPick(`${lib.id}`);
              })
          }, (lib: LibraryInfo) => `lp-${lib.id}-${picked.indexOf(`${lib.id}`) >= 0 ? 1 : 0}`)
        }
        .width('100%')
      }
    }
    .width('100%')
  }

  @Builder
  UserCard(u: AdminUserItem) {
    Column({ space: 10 }) {
      Row({ space: 10 }) {
        Stack({ alignContent: Alignment.Center }) {
          Text((u.display_name || u.username || 'U').substring(0, 1).toUpperCase())
            .fontSize(15)
            .fontWeight(FontWeight.Bold)
            .fontColor(u.is_disabled ? Theme.TEXT_FAINT : Theme.ON_ACCENT)
        }
        .width(38)
        .height(38)
        .borderRadius(19)
        .backgroundColor(u.is_disabled ? '#20FFFFFF' : (u.role === 'admin' ? Theme.ACCENT : Theme.accentAlpha(0.45)))

        Column({ space: 2 }) {
          Row({ space: 6 }) {
            Text(u.display_name || u.username)
              .fontSize(14)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
            Text(u.role === 'admin' ? '管理员' : '成员')
              .fontSize(9.5)
              .fontColor(u.role === 'admin' ? Theme.ON_ACCENT : Theme.ACCENT_INK)
              .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
              .backgroundColor(u.role === 'admin' ? Theme.ACCENT : Theme.accentAlpha(0.18))
              .borderRadius(Theme.R_PILL)
            if (u.is_disabled) {
              Text('已停用')
                .fontSize(9.5)
                .fontColor(Theme.DANGER)
                .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
                .backgroundColor('#24FF5A5A')
                .borderRadius(Theme.R_PILL)
            }
            if (u.hidden_on_login) {
              Text('登录隐藏')
                .fontSize(9.5)
                .fontColor(Theme.GOLD)
                .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
                .backgroundColor('#24F2C14E')
                .borderRadius(Theme.R_PILL)
            }
          }
          Text(`@${u.username} · ${u.allowed_library_ids === null ? '全部库' : `${u.allowed_library_ids.length} 个库`} · 在线 ${u.active_sessions} 台`)
            .fontSize(11)
            .fontColor(Theme.TEXT_FAINT)
            .fontFeature('"tnum" 1')
        }
        .alignItems(HorizontalAlign.Start)
        .layoutWeight(1)
      }
      .width('100%')

      Row({ space: 6 }) {
        Text(this.editUserId === u.id ? '收起权限' : '权限与分库')
          .fontSize(11)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.ACCENT_INK)
          .padding({ left: 10, right: 10, top: 5, bottom: 5 })
          .backgroundColor(Theme.accentAlpha(0.18))
          .borderRadius(Theme.R_PILL)
          .onClick(() => {
            this.openUserEditor(u);
          })

        Text('改密')
          .fontSize(11)
          .fontColor(Theme.TEXT)
          .padding({ left: 10, right: 10, top: 5, bottom: 5 })
          .backgroundColor(Theme.CARD_HI)
          .borderRadius(Theme.R_PILL)
          .onClick(() => {
            this.editUserId = -1;
            this.resetUserId = this.resetUserId === u.id ? -1 : u.id;
            this.resetPass = '';
          })

        Text(u.is_disabled ? '启用' : '停用')
          .fontSize(11)
          .fontColor(u.is_disabled ? '#8EE6B4' : Theme.GOLD)
          .padding({ left: 10, right: 10, top: 5, bottom: 5 })
          .backgroundColor('#14FFFFFF')
          .borderRadius(Theme.R_PILL)
          .onClick(() => {
            this.toggleDisableUser(u);
          })

        Blank()

        if (u.role !== 'admin') {
          Text('删除')
            .fontSize(11)
            .fontColor(Theme.DANGER)
            .padding({ left: 8, right: 8, top: 5, bottom: 5 })
            .onClick(() => {
              this.removeUser(u);
            })
        }
      }
      .width('100%')

      if (this.editUserId === u.id) {
        Column({ space: 8 }) {
          Row({ space: 8 }) {
            Text('角色')
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            ForEach(['viewer', 'admin'], (r: string) => {
              Text(r === 'admin' ? '管理员' : '普通成员')
                .fontSize(11)
                .fontColor(this.editRole === r ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                .backgroundColor(this.editRole === r ? Theme.ACCENT : '#14FFFFFF')
                .borderRadius(Theme.R_PILL)
                .onClick(() => {
                  this.editRole = r;
                })
            }, (r: string) => `er-${u.id}-${r}-${this.editRole === r ? 1 : 0}`)
          }
          .width('100%')

          this.LibraryScopePicker(
            this.editAllLibs,
            this.editLibIds,
            (v: boolean) => {
              this.editAllLibs = v;
            },
            (idStr: string) => {
              this.editLibIds = this.toggleIdInList(this.editLibIds, idStr);
            }
          )

          Row() {
            Text('在登录选人页隐藏此用户')
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            Toggle({ type: ToggleType.Switch, isOn: this.editHidden })
              .selectedColor(Theme.ACCENT)
              .onChange((v: boolean) => {
                this.editHidden = v;
              })
          }
          .width('100%')

          Row() {
            Text('允许离线下载')
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            Toggle({ type: ToggleType.Switch, isOn: this.editCanDl })
              .selectedColor(Theme.ACCENT)
              .onChange((v: boolean) => {
                this.editCanDl = v;
              })
          }
          .width('100%')

          Row() {
            Text('允许使用 AI 助手与剧情拆解')
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            Toggle({ type: ToggleType.Switch, isOn: this.editCanAi })
              .selectedColor(Theme.ACCENT)
              .onChange((v: boolean) => {
                this.editCanAi = v;
              })
          }
          .width('100%')

          Row() {
            Text('允许投屏 / 编辑元数据')
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            Row({ space: 8 }) {
              Text(this.editCanCast ? '投屏开' : '投屏关')
                .fontSize(11)
                .fontColor(this.editCanCast ? '#8EE6B4' : Theme.TEXT_FAINT)
                .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                .backgroundColor('#14FFFFFF')
                .borderRadius(Theme.R_PILL)
                .onClick(() => {
                  this.editCanCast = !this.editCanCast;
                })
              Text(this.editCanEdit ? '改元数据开' : '改元数据关')
                .fontSize(11)
                .fontColor(this.editCanEdit ? '#8EE6B4' : Theme.TEXT_FAINT)
                .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                .backgroundColor('#14FFFFFF')
                .borderRadius(Theme.R_PILL)
                .onClick(() => {
                  this.editCanEdit = !this.editCanEdit;
                })
            }
          }
          .width('100%')

          Row({ space: 8 }) {
            TextInput({ text: this.editBudget, placeholder: 'AI 日限 USD（留空不限）' })
              .layoutWeight(1)
              .height(36)
              .backgroundColor('#141114')
              .border({ width: 0.75, color: Theme.STROKE })
              .borderRadius(10)
              .fontColor(Theme.TEXT)
              .fontSize(12)
              .placeholderColor(Theme.TEXT_FAINT)
              .onChange((v: string) => {
                this.editBudget = v;
              })
            ForEach([0, 1, 2, 3], (ms: number) => {
              Text(ms === 0 ? '并发不限' : `${ms}台`)
                .fontSize(10.5)
                .fontColor(this.editMaxSess === ms ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                .padding({ left: 7, right: 7, top: 5, bottom: 5 })
                .backgroundColor(this.editMaxSess === ms ? Theme.accentAlpha(0.22) : '#14FFFFFF')
                .borderRadius(8)
                .onClick(() => {
                  this.editMaxSess = ms;
                })
            }, (ms: number) => `ms-${u.id}-${ms}-${this.editMaxSess === ms ? 1 : 0}`)
          }
          .width('100%')

          Button(this.savingUser ? '保存中…' : '保存权限与分库配置')
            .width('100%')
            .height(36)
            .backgroundColor(Color.Transparent)
            .linearGradient(Theme.ctaGradient())
            .fontColor(Theme.ON_ACCENT)
            .fontSize(12.5)
            .fontWeight(FontWeight.Medium)
            .borderRadius(Theme.R_PILL)
            .enabled(!this.savingUser)
            .onClick(() => {
              this.saveUserPatch(u);
            })
        }
        .width('100%')
        .padding(12)
        .backgroundColor('#121014')
        .borderRadius(12)
      }

      if (this.resetUserId === u.id) {
        Column({ space: 8 }) {
          TextInput({ text: this.resetPass, placeholder: '输入新密码（至少 6 位）' })
            .type(InputType.Password)
            .height(38)
            .backgroundColor('#141114')
            .border({ width: 0.75, color: Theme.inkAlpha(0.35) })
            .borderRadius(10)
            .fontColor(Theme.TEXT)
            .fontSize(12.5)
            .placeholderColor(Theme.TEXT_FAINT)
            .onChange((v: string) => {
              this.resetPass = v;
            })
          Row() {
            Text('同时踢下线该账号全部已登录设备')
              .fontSize(11.5)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            Toggle({ type: ToggleType.Switch, isOn: this.resetRevoke })
              .selectedColor(Theme.ACCENT)
              .onChange((v: boolean) => {
                this.resetRevoke = v;
              })
          }
          .width('100%')
          Button('确认重置密码')
            .width('100%')
            .height(36)
            .backgroundColor(Theme.ACCENT)
            .fontColor(Theme.ON_ACCENT)
            .fontSize(12.5)
            .borderRadius(Theme.R_PILL)
            .onClick(() => {
              this.submitResetPassword(u);
            })
        }
        .width('100%')
        .padding(12)
        .backgroundColor('#121014')
        .borderRadius(12)
      }
    }
    .width('100%')
    .padding(14)
    .backgroundColor(Theme.CARD)
    .border({ width: 0.75, color: Theme.STROKE })
    .borderRadius(16)
  }

  build() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()

        Scroll() {
          Column({ space: 12 }) {
            Column().height(this.barH() + 6)

            // 顶部三段切换
            Row({ space: 6 }) {
              ForEach(['users', 'sessions', 'policy'], (t: string) => {
                Text(t === 'users' ? '用户与分库' : (t === 'sessions' ? '在线设备' : '安全与发现'))
                  .layoutWeight(1)
                  .height(34)
                  .textAlign(TextAlign.Center)
                  .fontSize(12)
                  .fontWeight(this.tab === t ? FontWeight.Medium : FontWeight.Normal)
                  .fontColor(this.tab === t ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                  .backgroundColor(this.tab === t ? Theme.ACCENT : Theme.CARD)
                  .border({
                    width: 0.75,
                    color: this.tab === t ? Theme.ACCENT : Theme.STROKE
                  })
                  .borderRadius(Theme.R_PILL)
                  .onClick(() => {
                    this.tab = t;
                    this.load();
                  })
              }, (t: string) => `uat-${t}-${this.tab === t ? 1 : 0}`)
            }
            .width('100%')

            if (this.errMsg.length > 0) {
              Text(this.errMsg)
                .fontSize(12.5)
                .fontColor(Theme.DANGER)
                .width('100%')
                .padding(14)
                .backgroundColor(Theme.CARD)
                .border({ width: 0.75, color: '#38FF5A5A' })
                .borderRadius(16)
            } else if (this.tab === 'users') {
              // 新建用户面板
              Column({ space: 10 }) {
                Row() {
                  Text('新建成员 / 管理员账号')
                    .fontSize(13.5)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT)
                  Blank()
                  Text(this.createOpen ? '收起' : '+ 新建')
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ACCENT_INK)
                }
                .width('100%')
                .onClick(() => {
                  this.createOpen = !this.createOpen;
                })

                if (this.createOpen) {
                  Column({ space: 8 }) {
                    Row({ space: 8 }) {
                      TextInput({ text: this.newUsername, placeholder: '登录用户名' })
                        .layoutWeight(1)
                        .height(38)
                        .backgroundColor('#141114')
                        .border({ width: 0.75, color: Theme.STROKE })
                        .borderRadius(10)
                        .fontColor(Theme.TEXT)
                        .fontSize(12.5)
                        .placeholderColor(Theme.TEXT_FAINT)
                        .onChange((v: string) => {
                          this.newUsername = v;
                        })
                      TextInput({ text: this.newDisplayName, placeholder: '显示昵称（选填）' })
                        .layoutWeight(1)
                        .height(38)
                        .backgroundColor('#141114')
                        .border({ width: 0.75, color: Theme.STROKE })
                        .borderRadius(10)
                        .fontColor(Theme.TEXT)
                        .fontSize(12.5)
                        .placeholderColor(Theme.TEXT_FAINT)
                        .onChange((v: string) => {
                          this.newDisplayName = v;
                        })
                    }
                    .width('100%')

                    TextInput({ text: this.newPassword, placeholder: '初始密码（至少 6 位）' })
                      .type(InputType.Password)
                      .height(38)
                      .backgroundColor('#141114')
                      .border({ width: 0.75, color: Theme.STROKE })
                      .borderRadius(10)
                      .fontColor(Theme.TEXT)
                      .fontSize(12.5)
                      .placeholderColor(Theme.TEXT_FAINT)
                      .onChange((v: string) => {
                        this.newPassword = v;
                      })

                    Row({ space: 8 }) {
                      Text('角色')
                        .fontSize(12)
                        .fontColor(Theme.TEXT_DIM)
                      Blank()
                      ForEach(['viewer', 'admin'], (r: string) => {
                        Text(r === 'admin' ? '管理员' : '普通成员')
                          .fontSize(11)
                          .fontColor(this.newRole === r ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                          .padding({ left: 10, right: 10, top: 4, bottom: 4 })
                          .backgroundColor(this.newRole === r ? Theme.ACCENT : '#14FFFFFF')
                          .borderRadius(Theme.R_PILL)
                          .onClick(() => {
                            this.newRole = r;
                          })
                      }, (r: string) => `nr-${r}-${this.newRole === r ? 1 : 0}`)
                    }
                    .width('100%')

                    this.LibraryScopePicker(
                      this.newAllLibs,
                      this.newLibIds,
                      (v: boolean) => {
                        this.newAllLibs = v;
                      },
                      (idStr: string) => {
                        this.newLibIds = this.toggleIdInList(this.newLibIds, idStr);
                      }
                    )

                    Row() {
                      Text('在登录页隐藏此账号')
                        .fontSize(12)
                        .fontColor(Theme.TEXT_DIM)
                      Blank()
                      Toggle({ type: ToggleType.Switch, isOn: this.newHidden })
                        .selectedColor(Theme.ACCENT)
                        .onChange((v: boolean) => {
                          this.newHidden = v;
                        })
                    }
                    .width('100%')

                    Button(this.creating ? '创建中…' : '创建账号')
                      .width('100%')
                      .height(38)
                      .backgroundColor(Color.Transparent)
                      .linearGradient(Theme.ctaGradient())
                      .fontColor(Theme.ON_ACCENT)
                      .fontSize(13)
                      .fontWeight(FontWeight.Medium)
                      .borderRadius(Theme.R_PILL)
                      .enabled(!this.creating)
                      .onClick(() => {
                        this.submitCreateUser();
                      })
                  }
                  .width('100%')
                }
              }
              .width('100%')
              .padding(14)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.inkAlpha(0.32) })
              .borderRadius(16)

              SettingsSectionTitle({ title: '全部账号', hint: `${this.users.length} 人` })
              ForEach(this.users, (u: AdminUserItem) => {
                this.UserCard(u)
              }, (u: AdminUserItem) => `au-${u.id}-${u.role}-${u.is_disabled ? 1 : 0}-${u.hidden_on_login ? 1 : 0}-${this.editUserId === u.id ? 1 : 0}-${this.resetUserId === u.id ? 1 : 0}-${u.active_sessions}`)
            } else if (this.tab === 'sessions') {
              SettingsSectionTitle({ title: '全服活跃设备监控', hint: `${this.sessions.length} 台在线` })
              if (this.sessions.length === 0) {
                Text('当前暂无活跃会话')
                  .fontSize(12.5)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                  .padding(24)
                  .textAlign(TextAlign.Center)
                  .backgroundColor(Theme.CARD)
                  .borderRadius(16)
              } else {
                Column() {
                  ForEach(this.sessions, (s: SessionItem, idx: number) => {
                    Column() {
                      if (idx > 0) {
                        SettingsRowDivider({ indent: 14 })
                      }
                      Row({ space: 10 }) {
                        Column({ space: 3 }) {
                          Row({ space: 6 }) {
                            Text(`${s.display_name} (@${s.username})`)
                              .fontSize(13)
                              .fontWeight(FontWeight.Medium)
                              .fontColor(Theme.TEXT)
                            Text(s.role === 'admin' ? '管理员' : '成员')
                              .fontSize(9.5)
                              .fontColor(Theme.ACCENT_INK)
                              .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
                              .backgroundColor(Theme.accentAlpha(0.16))
                              .borderRadius(Theme.R_PILL)
                          }
                          Text(`${s.device_name} · ${s.device_type || 'client'} · ${s.ip || 'LAN'}`)
                            .fontSize(11)
                            .fontColor(Theme.TEXT_DIM)
                          Text(`最近活跃 ${s.last_seen_at.length >= 16 ? s.last_seen_at.substring(5, 16) : s.created_at.substring(5, 16)}`)
                            .fontSize(10)
                            .fontColor(Theme.TEXT_FAINT)
                            .fontFeature('"tnum" 1')
                        }
                        .alignItems(HorizontalAlign.Start)
                        .layoutWeight(1)

                        Text('踢下线')
                          .fontSize(11.5)
                          .fontWeight(FontWeight.Medium)
                          .fontColor(Theme.DANGER)
                          .padding({ left: 10, right: 10, top: 6, bottom: 6 })
                          .backgroundColor('#20FF5A5A')
                          .borderRadius(Theme.R_PILL)
                          .onClick(() => {
                            this.kickSession(s);
                          })
                      }
                      .width('100%')
                      .padding({ left: 14, right: 14, top: 11, bottom: 11 })
                      .alignItems(VerticalAlign.Center)
                    }
                  }, (s: SessionItem) => `as-${s.session_ref}-${s.last_seen_at}`)
                }
                .width('100%')
                .backgroundColor(Theme.CARD)
                .border({ width: 0.75, color: Theme.STROKE })
                .borderRadius(16)
                .clip(true)
              }
            } else {
              // 登录安全策略
              SettingsSectionTitle({ title: 'Emby 级登录安全策略' })
              Column({ space: 10 }) {
                Row() {
                  Column({ space: 2 }) {
                    Text('外网访问自动隐藏用户列表')
                      .fontSize(13)
                      .fontColor(Theme.TEXT)
                    Text('公网入口强制手输账号密码，防止暴露家庭成员名')
                      .fontSize(10.5)
                      .fontColor(Theme.TEXT_FAINT)
                  }
                  .alignItems(HorizontalAlign.Start)
                  .layoutWeight(1)
                  Toggle({ type: ToggleType.Switch, isOn: this.authPolicy.hide_users_on_wan })
                    .selectedColor(Theme.ACCENT)
                    .onChange((v: boolean) => {
                      this.authPolicy = {
                        hide_users_on_wan: v,
                        hide_all_public_users: this.authPolicy.hide_all_public_users,
                        session_limit_policy: this.authPolicy.session_limit_policy
                      };
                    })
                }
                .width('100%')

                Row() {
                  Text('全局隐藏登录选人列表（含局域网）')
                    .fontSize(13)
                    .fontColor(Theme.TEXT)
                    .layoutWeight(1)
                  Toggle({ type: ToggleType.Switch, isOn: this.authPolicy.hide_all_public_users })
                    .selectedColor(Theme.ACCENT)
                    .onChange((v: boolean) => {
                      this.authPolicy = {
                        hide_users_on_wan: this.authPolicy.hide_users_on_wan,
                        hide_all_public_users: v,
                        session_limit_policy: this.authPolicy.session_limit_policy
                      };
                    })
                }
                .width('100%')

                Row({ space: 6 }) {
                  Text('并发超限策略')
                    .fontSize(12.5)
                    .fontColor(Theme.TEXT_DIM)
                  Blank()
                  ForEach(['evict_oldest', 'reject_new'], (pol: string) => {
                    Text(pol === 'evict_oldest' ? '踢出最早设备' : '拒绝新登录')
                      .fontSize(11)
                      .fontColor(this.authPolicy.session_limit_policy === pol ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                      .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                      .backgroundColor(this.authPolicy.session_limit_policy === pol ? Theme.ACCENT : '#14FFFFFF')
                      .borderRadius(Theme.R_PILL)
                      .onClick(() => {
                        this.authPolicy = {
                          hide_users_on_wan: this.authPolicy.hide_users_on_wan,
                          hide_all_public_users: this.authPolicy.hide_all_public_users,
                          session_limit_policy: pol
                        };
                      })
                  }, (pol: string) => `slp-${pol}-${this.authPolicy.session_limit_policy === pol ? 1 : 0}`)
                }
                .width('100%')

                Button(this.savingPolicy ? '保存中…' : '保存登录安全策略')
                  .width('100%')
                  .height(38)
                  .backgroundColor(Theme.accentAlpha(0.20))
                  .border({ width: 0.75, color: Theme.inkAlpha(0.45) })
                  .borderRadius(Theme.R_PILL)
                  .fontColor(Theme.ACCENT_INK)
                  .fontSize(12.5)
                  .fontWeight(FontWeight.Medium)
                  .enabled(!this.savingPolicy)
                  .onClick(() => {
                    this.saveAuthPolicy();
                  })
              }
              .width('100%')
              .padding(14)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE })
              .borderRadius(16)

              // 局域网自动发现服务端配置
              SettingsSectionTitle({ title: '局域网自动发现（UDP 8781 + mDNS）' })
              Column({ space: 10 }) {
                if (this.lanStatus !== undefined) {
                  Row({ space: 8 }) {
                    Text(this.lanStatus.runtime.udp_running ? `UDP ${this.lanStatus.runtime.udp_bound_port} 运行中` : 'UDP 未运行')
                      .fontSize(10.5)
                      .fontColor(this.lanStatus.runtime.udp_running ? '#8EE6B4' : Theme.GOLD)
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor('#18FFFFFF')
                      .borderRadius(Theme.R_PILL)
                    Text(this.lanStatus.runtime.mdns_running ? `mDNS (${this.lanStatus.runtime.mdns_backend})` : 'mDNS 关闭')
                      .fontSize(10.5)
                      .fontColor(this.lanStatus.runtime.mdns_running ? '#8EE6B4' : Theme.TEXT_FAINT)
                      .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                      .backgroundColor('#18FFFFFF')
                      .borderRadius(Theme.R_PILL)
                  }
                  .width('100%')

                  if (this.lanStatus.runtime.local_ips.length > 0) {
                    Text(`服务端局域网 IP：${this.lanStatus.runtime.local_ips.join(' · ')}`)
                      .fontSize(11)
                      .fontColor(Theme.TEXT_FAINT)
                      .width('100%')
                  }
                }

                Row() {
                  Text('允许局域网设备零配置发现本服务')
                    .fontSize(13)
                    .fontColor(Theme.TEXT)
                    .layoutWeight(1)
                  Toggle({ type: ToggleType.Switch, isOn: this.draftLanEnabled })
                    .selectedColor(Theme.ACCENT)
                    .onChange((v: boolean) => {
                      this.draftLanEnabled = v;
                    })
                }
                .width('100%')

                TextInput({ text: this.draftServerName, placeholder: '服务端显示名称（如 客厅 NAS · AVera）' })
                  .height(38)
                  .backgroundColor('#141114')
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(10)
                  .fontColor(Theme.TEXT)
                  .fontSize(12.5)
                  .placeholderColor(Theme.TEXT_FAINT)
                  .onChange((v: string) => {
                    this.draftServerName = v;
                  })

                Row() {
                  Text('发现应答中附带公网地址（供同局域网客户端一键同步）')
                    .fontSize(12)
                    .fontColor(Theme.TEXT_DIM)
                    .layoutWeight(1)
                  Toggle({ type: ToggleType.Switch, isOn: this.draftShareWan })
                    .selectedColor(Theme.ACCENT)
                    .onChange((v: boolean) => {
                      this.draftShareWan = v;
                    })
                }
                .width('100%')

                if (this.draftShareWan) {
                  TextInput({ text: this.draftWanUrl, placeholder: 'https://your-domain.example' })
                    .height(38)
                    .backgroundColor('#141114')
                    .border({ width: 0.75, color: Theme.STROKE })
                    .borderRadius(10)
                    .fontColor(Theme.TEXT)
                    .fontSize(12.5)
                    .placeholderColor(Theme.TEXT_FAINT)
                    .onChange((v: string) => {
                      this.draftWanUrl = v;
                    })
                }

                Button(this.savingPolicy ? '保存中…' : '保存发现配置')
                  .width('100%')
                  .height(38)
                  .backgroundColor(Color.Transparent)
                  .linearGradient(Theme.ctaGradient())
                  .fontColor(Theme.ON_ACCENT)
                  .fontSize(12.5)
                  .fontWeight(FontWeight.Medium)
                  .borderRadius(Theme.R_PILL)
                  .enabled(!this.savingPolicy)
                  .onClick(() => {
                    this.saveLanDiscovery();
                  })
              }
              .width('100%')
              .padding(14)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE })
              .borderRadius(16)
            }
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
