import { promptAction, router } from '@kit.ArkUI';
import { common } from '@kit.AbilityKit';
import { httpGet, probe } from '../common/Http';
import {
  ApiClient, LoginResult, PublicUserItem, PublicUsersResult, QrCreateResult, QrPollResult
} from '../common/ApiClient';
import { CrashInfo, clearCrashLog, crashInfo, uploadCrashLog } from '../common/CrashReporter';
import {
  DiscoveredServer, discoverLanServers, probeHttpDiscover
} from '../common/LanDiscovery';
import { Haptics } from '../common/Haptics';
import { NavBarWatch } from '../common/NavBarWatch';
import { setPageFullScreen } from '../common/PageFullscreen';
import {
  Store, normalizeBase, MODE_AUTO, MODE_LAN, MODE_WAN
} from '../common/Store';
import { Theme } from '../common/Theme';
import { GlassBack, PageTitle } from '../view/GlassKit';
import { SettingsAmbientGlow, SettingsRowDivider } from '../view/SettingsKit';

interface ConnectionPageParams {
  step?: string; // 'pick_server' | 'sign_in' | 'settings'
}

/**
 * Emby 级 2 步连接与登录向导 + 已登录后的简洁网络设置页。
 *
 * 严格隔离三种场景，绝不把「登录」与「工程网络参数」糊在一屏里：
 *  1. `pick_server`（第 1 步 · 选择服务器）：自动扫描局域网 AVera 服务端点选直进，或单行手输地址校验直进；
 *  2. `sign_in`（第 2 步 · 账号登录）：大头像选人网格 + 单密码框直登（兼容隐藏账号手输、首次建管理员、按需展开 8 位短码授权）；
 *  3. `settings`（已登录 · 网络与双线设置）：当前连接概览、局域网/外网双线切换、为他机批准短码；旧双端口/Token/崩溃日志全部默认折叠。
 */
@Entry
@Component
struct SettingsConnectionPage {
  // 页面三态：pick_server | sign_in | settings
  @State step: string = 'pick_server';

  // Step 1：选服务器
  @State discovered: DiscoveredServer[] = [];
  @State discovering: boolean = false;
  @State manualAddr: string = '';
  @State probingAddr: boolean = false;
  @State step1Err: string = '';

  // 当前选中的服务器上下文（Step 1 → Step 2）
  @State activeUrl: string = '';
  @State activeServerName: string = 'AVera 服务端';
  @State activeServerId: string = Store.I.serverId;
  @State activeWanHint: string = '';
  @State setupRequired: boolean = false;

  // Step 2：选人 / 密码 / 初始化 / 短码登录
  @State publicUsers: PublicUserItem[] = [];
  @State hiddenReason: string = '';
  @State loadingUsers: boolean = false;
  @State manualLogin: boolean = false;
  @State pickedUser: string = '';
  @State loginUser: string = '';
  @State loginPass: string = '';
  @State showPass: boolean = false;
  @State setupConfirmPass: string = '';
  @State loginBusy: boolean = false;
  @State loginErr: string = '';
  @State qrOpen: boolean = false;
  @State qrCode: string = '';
  @State qrStatus: string = '';
  private qrPollTimer: number = -1;
  private enteringHome: boolean = false;
  private disposed: boolean = false;
  private resetting: boolean = false;

  // Step 3：已登录的网络设置
  @State draftMode: string = Store.I.mode;
  @State draftLan: string = Store.I.lanAmane;
  @State draftWan: string = Store.I.wanAmane;
  @State draftLegacyUser: string = Store.I.lanUser !== Store.I.lanAmane ? Store.I.lanUser : '';
  @State draftToken: string = Store.I.token;
  @State showToken: boolean = false;
  @State testing: boolean = false;
  @State pingMs: number = -1;
  @State serverVer: string = '';
  @State netTip: string = '';
  @State netTipOk: boolean = true;
  @State approveInput: string = '';
  @State approveBusy: boolean = false;
  @State advOpen: boolean = false;
  @State crashText: string = '';

  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaDisplayName') curDisplayName: string = '';
  @StorageProp('averaUserName') curUserName: string = '';
  @StorageProp('averaIsAdmin') curIsAdmin: boolean = true;
  private navStack: NavPathStack = new NavPathStack();

  aboutToAppear(): void {
    this.disposed = false;
    this.refreshCrash();
    const params = router.getParams() as ConnectionPageParams | undefined;
    const reqStep: string = params?.step ?? '';

    const savedBase: string = this.currentSavedBase();
    const hasServer: boolean = savedBase.length > 0;
    const hasToken: boolean = Store.I.token.length > 0;

    if (reqStep === 'pick_server') {
      this.enterPickServer();
    } else if (reqStep === 'sign_in' && hasServer) {
      this.enterSignIn(savedBase, 'AVera 服务端', Store.I.serverId, false);
    } else if (reqStep === 'settings' && hasServer && hasToken) {
      this.step = 'settings';
      this.quickPingCurrent();
    } else if (hasServer && hasToken) {
      this.step = 'settings';
      this.quickPingCurrent();
    } else if (hasServer) {
      this.enterSignIn(savedBase, 'AVera 服务端', Store.I.serverId, false);
    } else {
      this.enterPickServer();
    }
  }

  onPageShow(): void {
    setPageFullScreen(getContext(this), true);
  }

  aboutToDisappear(): void {
    this.disposed = true;
    this.stopQrPoll();
  }

  private toast(msg: string): void {
    try {
      promptAction.showToast({ message: msg, duration: 2200 });
    } catch (_ignored) {
      // ignore
    }
  }

  private stopQrPoll(): void {
    if (this.qrPollTimer >= 0) {
      clearInterval(this.qrPollTimer);
      this.qrPollTimer = -1;
    }
  }

  private currentSavedBase(): string {
    if (Store.I.mode === MODE_WAN && Store.I.wanAmane.length > 0) {
      return Store.I.wanAmane;
    }
    if (Store.I.lanAmane.length > 0) {
      return Store.I.lanAmane;
    }
    if (Store.I.lanUser.length > 0) {
      return Store.I.lanUser;
    }
    return Store.I.wanAmane;
  }

  private shortHost(url: string): string {
    return url.replace(/^https?:\/\//i, '').replace(/\/+$/, '');
  }

  // ==================== Step 1：选择服务器 ====================

  private enterPickServer(): void {
    this.stopQrPoll();
    this.step = 'pick_server';
    this.step1Err = '';
    if (this.manualAddr.length === 0) {
      this.manualAddr = this.currentSavedBase();
    }
    this.runLanScan();
  }

  private async runLanScan(): Promise<void> {
    if (this.discovering) {
      return;
    }
    this.discovering = true;
    const live: DiscoveredServer[] = [];
    const seen: Set<string> = new Set<string>();
    try {
      const list: DiscoveredServer[] = await discoverLanServers({
        knownLanUrl: this.draftLan,
        enableSubnetFallback: true,
        onFound: (srv: DiscoveredServer) => {
          if (!seen.has(srv.server_id)) {
            seen.add(srv.server_id);
            live.push(srv);
            this.discovered = live.slice();
          }
        }
      });
      this.discovered = list;
    } catch (_ignored) {
      // keep manual fallback cleanly available
    }
    this.discovering = false;
  }

  private pickDiscovered(srv: DiscoveredServer): void {
    Haptics.tap();
    this.activeWanHint = srv.wan_url;
    this.draftLan = srv.url;
    this.enterSignIn(srv.url, srv.server_name, srv.server_id, srv.setup_required);
  }

  private async connectManualServer(): Promise<void> {
    const raw: string = this.manualAddr.trim();
    if (raw.length === 0) {
      this.step1Err = '请输入服务器地址，例如 192.168.1.50:8780 或 https://你的域名';
      return;
    }
    const defaultScheme: string = raw.indexOf(':') >= 0 || /^\d+\.\d+\.\d+\.\d+/.test(raw) ? 'http' : 'https';
    const url: string = normalizeBase(raw, defaultScheme);
    this.probingAddr = true;
    this.step1Err = '';
    try {
      // 优先走 /api/v1/discover 拿到服务名与永久 server_id
      const disc: DiscoveredServer | undefined = await probeHttpDiscover(url, 2500, 'http');
      if (disc !== undefined) {
        this.probingAddr = false;
        this.activeWanHint = disc.wan_url;
        this.enterSignIn(url, disc.server_name, disc.server_id, disc.setup_required);
        return;
      }
      // 兼容关闭了发现接口或旧版服务端：探 /api/v1/health 或 /api/user/ping
      const ok: boolean = await probe(`${url}/api/v1/health`, 2500)
        || await probe(`${url}/api/user/ping`, 2500);
      this.probingAddr = false;
      if (ok) {
        this.enterSignIn(url, this.shortHost(url), '', false);
      } else {
        this.step1Err = `无法连接到 ${url}，请检查设备是否在同一网络、端口是否正确`;
      }
    } catch (_err) {
      this.probingAddr = false;
      this.step1Err = `无法连接到 ${url}，请核对地址与端口`;
    }
  }

  // ==================== Step 2：选人 / 密码 / 短码登录 ====================

  private enterSignIn(url: string, name: string, serverId: string, setupReq: boolean): void {
    this.stopQrPoll();
    this.step = 'sign_in';
    this.activeUrl = url;
    this.activeServerName = name.length > 0 ? name : this.shortHost(url);
    this.activeServerId = serverId;
    this.setupRequired = setupReq;
    this.loginErr = '';
    this.loginPass = '';
    this.setupConfirmPass = '';
    this.qrOpen = false;
    this.qrCode = '';
    this.qrStatus = '';
    this.manualLogin = false;
    this.pickedUser = '';
    this.loadSignInContext(url);
  }

  private async loadSignInContext(base: string): Promise<void> {
    this.loadingUsers = true;
    // 1. 顺带确认是否首次初始化及服务名（若直接从已保存地址进入 Step 2）
    try {
      const disc: DiscoveredServer | undefined = await probeHttpDiscover(base, 1500, 'http');
      if (disc !== undefined) {
        this.activeServerName = disc.server_name;
        if (disc.server_id.length > 0) {
          this.activeServerId = disc.server_id;
        }
        this.setupRequired = disc.setup_required;
        if (disc.setup_required) {
          this.loginUser = 'admin';
          this.loadingUsers = false;
          return;
        }
      }
    } catch (_ignored) {
      // ignore
    }

    // 2. 拉取 Emby 式公开头像列表
    try {
      const res: PublicUsersResult = await ApiClient.getPublicUsers(base);
      this.publicUsers = res.items;
      this.hiddenReason = res.hidden_reason;
      if (res.items.length > 0) {
        this.manualLogin = false;
        this.pickedUser = res.items[0].username;
        this.loginUser = res.items[0].username;
      } else {
        this.manualLogin = true;
        this.pickedUser = '';
      }
    } catch (_err) {
      this.publicUsers = [];
      this.hiddenReason = '';
      this.manualLogin = true;
      this.pickedUser = '';
    }
    this.loadingUsers = false;
  }

  private initialOf(u: PublicUserItem): string {
    const s: string = (u.display_name || u.username || 'A').trim();
    return s.length > 0 ? s.substring(0, 1).toUpperCase() : 'A';
  }

  private pickedDisplayName(): string {
    for (let i = 0; i < this.publicUsers.length; i++) {
      if (this.publicUsers[i].username === this.pickedUser) {
        return this.publicUsers[i].display_name || this.publicUsers[i].username;
      }
    }
    return this.pickedUser;
  }

  private clearStackAndResetNavBar(): void {
    router.clear();
    NavBarWatch.reset();
  }

  private async enterHomeFresh(): Promise<void> {
    this.stopQrPoll();
    this.clearStackAndResetNavBar();
    await router.replaceUrl({ url: 'pages/Index' });
  }

  private async persistAndEnterHome(token: string): Promise<void> {
    if (this.enteringHome || this.disposed || this.resetting) {
      return;
    }
    this.enteringHome = true;
    let entered: boolean = false;
    try {
      const isHttpsPublic: boolean = this.activeUrl.startsWith('https://')
        && this.activeUrl.indexOf('127.0.0.1') < 0
        && this.activeUrl.indexOf('192.168.') < 0
        && this.activeUrl.indexOf('10.') < 0;
      if (isHttpsPublic) {
        Store.I.wanAmane = this.activeUrl;
        Store.I.wanUser = '';
        if (Store.I.lanAmane.length === 0) {
          Store.I.mode = MODE_WAN;
        }
      } else {
        Store.I.lanAmane = this.activeUrl;
        Store.I.lanUser = this.activeUrl;
        // 绝不覆盖用户已配置的外网地址；若外网为空且服务端共享了公网地址才不强制写入，保持纯净
      }
      if (this.activeServerId.length > 0) {
        Store.I.serverId = this.activeServerId;
      }
      Store.I.replaceAccountSession(token.trim());
      await Store.I.saveAsync();
      await this.enterHomeFresh();
      entered = true;
    } finally {
      if (!entered) {
        this.enteringHome = false;
      }
    }
  }

  private async submitLogin(): Promise<void> {
    if (this.loginBusy || this.enteringHome) {
      return;
    }
    const uname: string = this.manualLogin ? this.loginUser.trim() : this.pickedUser.trim();
    if (uname.length === 0) {
      this.loginErr = '请输入用户名';
      return;
    }
    if (this.loginPass.length === 0) {
      this.loginErr = '请输入密码';
      return;
    }
    this.loginBusy = true;
    this.loginErr = '';
    try {
      const res: LoginResult = await ApiClient.login(this.activeUrl, uname, this.loginPass, 'AVera HarmonyOS');
      if (res.ok && res.bearer_token.length > 0) {
        this.stopQrPoll();
        Haptics.tap();
        if (res.session_notice !== undefined && res.session_notice.length > 0) {
          this.toast(res.session_notice);
        }
        this.loginPass = '';
        await this.persistAndEnterHome(res.bearer_token);
        return;
      }
      this.loginErr = '登录失败，未获取到有效凭据';
    } catch (err) {
      const msg: string = err instanceof Error ? err.message : '';
      if (msg.indexOf('403') >= 0 || msg.indexOf('停用') >= 0 || msg.indexOf('disabled') >= 0) {
        this.loginErr = '该账号已被停用或达到并发设备上限，请联系管理员';
      } else if (msg.indexOf('401') >= 0 || msg.indexOf('Invalid') >= 0) {
        this.loginErr = '用户名或密码不正确，请重试';
      } else if (msg.indexOf('429') >= 0) {
        this.loginErr = '尝试次数过多，请稍后再试';
      } else {
        this.loginErr = `无法连接服务器 ${this.shortHost(this.activeUrl)}，请检查网络`;
      }
    }
    this.loginBusy = false;
  }

  private async submitSetupAdmin(): Promise<void> {
    if (this.loginBusy || this.enteringHome) {
      return;
    }
    const uname: string = this.loginUser.trim() || 'admin';
    if (this.loginPass.length < 6) {
      this.loginErr = '管理员密码至少 6 位';
      return;
    }
    if (this.loginPass !== this.setupConfirmPass) {
      this.loginErr = '两次输入的密码不一致';
      return;
    }
    this.loginBusy = true;
    this.loginErr = '';
    try {
      await ApiClient.setupAdmin(this.activeUrl, uname, this.loginPass);
      const res: LoginResult = await ApiClient.login(this.activeUrl, uname, this.loginPass, 'AVera HarmonyOS');
      if (res.ok && res.bearer_token.length > 0) {
        this.stopQrPoll();
        Haptics.tap();
        this.toast('管理员创建成功，欢迎使用 AVera');
        this.loginPass = '';
        this.setupConfirmPass = '';
        await this.persistAndEnterHome(res.bearer_token);
        return;
      }
      this.loginErr = '管理员已创建，请使用刚设置的密码登录';
      this.setupRequired = false;
    } catch (_err) {
      this.loginErr = '初始化失败，该服务器可能已有管理员账号';
      this.setupRequired = false;
    }
    this.loginBusy = false;
  }

  private async toggleQrLogin(): Promise<void> {
    if (this.qrOpen) {
      this.stopQrPoll();
      this.qrOpen = false;
      return;
    }
    this.qrOpen = true;
    await this.requestQrCode();
  }

  private async requestQrCode(): Promise<void> {
    this.stopQrPoll();
    this.qrStatus = '正在生成 8 位授权短码…';
    this.qrCode = '';
    try {
      const created: QrCreateResult = await ApiClient.createQrSession(this.activeUrl, 'AVera HarmonyOS');
      if (!created.ok || created.code.length === 0) {
        this.qrStatus = '生成短码失败，请改用密码登录';
        return;
      }
      this.qrCode = created.code;
      this.qrStatus = '在已登录的 Web / 桌面端输入上方短码确认即可自动进入';
      this.qrPollTimer = setInterval(() => {
        this.pollQrOnce(created.code);
      }, 2500);
    } catch (_err) {
      this.qrStatus = '当前服务器暂不支持短码授权';
    }
  }

  private async pollQrOnce(code: string): Promise<void> {
    try {
      const res: QrPollResult = await ApiClient.pollQrSession(this.activeUrl, code);
      if (this.qrPollTimer < 0 || this.qrCode !== code || this.resetting || this.enteringHome) {
        return;
      }
      if (res.state === 'approved' && res.bearer_token !== undefined && res.bearer_token.length > 0) {
        this.stopQrPoll();
        Haptics.tap();
        this.toast('授权成功');
        await this.persistAndEnterHome(res.bearer_token);
      } else if (res.state === 'expired' || res.state === 'consumed') {
        this.stopQrPoll();
        this.qrStatus = '短码已过期，点击刷新重新获取';
      }
    } catch (_ignored) {
      // keep polling
    }
  }

  // ==================== Step 3：已登录后的网络设置 ====================

  private async quickPingCurrent(): Promise<void> {
    const base: string = this.currentSavedBase();
    if (base.length === 0) {
      return;
    }
    this.testing = true;
    const t0: number = Date.now();
    try {
      const txt: string = await httpGet(`${base}/api/user/ping`, Store.I.token);
      const obj = JSON.parse(txt) as Record<string, string>;
      this.pingMs = Math.max(1, Date.now() - t0);
      this.serverVer = obj['version'] || '在线';
    } catch (_ignored) {
      this.pingMs = -1;
    }
    this.testing = false;
  }

  private async saveNetworkSettings(): Promise<void> {
    if (this.enteringHome) {
      return;
    }
    const lan: string = normalizeBase(this.draftLan, 'http');
    const wan: string = normalizeBase(this.draftWan, 'https');
    const legUser: string = normalizeBase(this.draftLegacyUser, 'http');
    if (lan.length === 0 && wan.length === 0) {
      this.netTip = '局域网地址与外网地址不能同时为空';
      this.netTipOk = false;
      return;
    }
    this.enteringHome = true;
    let entered: boolean = false;
    try {
      const nextToken = this.draftToken.trim() || Store.I.token;
      const endpointChanged = Store.I.lanAmane !== lan || Store.I.wanAmane !== wan
        || Store.I.lanUser !== (legUser.length > 0 ? legUser : lan);
      Store.I.lanAmane = lan;
      Store.I.lanUser = legUser.length > 0 ? legUser : lan;
      Store.I.wanAmane = wan;
      Store.I.wanUser = '';
      Store.I.mode = this.draftMode;
      if (nextToken !== Store.I.token || endpointChanged) {
        Store.I.replaceAccountSession(nextToken);
      }
      await Store.I.saveAsync();
      Haptics.tap();
      this.toast('网络设置已保存，正在重连');
      await this.enterHomeFresh();
      entered = true;
    } catch (_err) {
      this.netTip = '保存网络设置失败，请重试';
      this.netTipOk = false;
    } finally {
      if (!entered) {
        this.enteringHome = false;
      }
    }
  }

  private async doApprovePeerQr(): Promise<void> {
    const code: string = this.approveInput.trim().toUpperCase();
    if (code.length < 6) {
      this.toast('请输入其他设备屏幕上的 8 位短码');
      return;
    }
    this.approveBusy = true;
    try {
      await ApiClient.approveQrSession(code);
      this.approveInput = '';
      Haptics.tap();
      this.toast(`已批准短码 ${code}`);
    } catch (_err) {
      this.toast('批准失败：短码无效或已过期');
    }
    this.approveBusy = false;
  }

  private refreshCrash(): void {
    const ctx = getContext(this) as common.UIAbilityContext;
    const info: CrashInfo = crashInfo(ctx);
    this.crashText = info.exists ? `有崩溃日志（${info.lines} 行）` : '暂无崩溃日志';
  }

  private async uploadCrash(): Promise<void> {
    const ctx = getContext(this) as common.UIAbilityContext;
    const n: number = await uploadCrashLog(ctx);
    this.refreshCrash();
    this.toast(n > 0 ? `已上报 ${n} 字符日志` : '无可上报日志');
  }

  private clearCrash(): void {
    const ctx = getContext(this) as common.UIAbilityContext;
    clearCrashLog(ctx);
    this.refreshCrash();
    this.toast('已清理本地崩溃日志');
  }

  private async resetAllConnection(): Promise<void> {
    if (this.resetting || this.enteringHome || this.loginBusy) {
      return;
    }
    this.resetting = true;
    this.stopQrPoll();
    try {
      try {
        await ApiClient.logout();
      } catch (_ignored) {
        // 远端注销失败不阻断本机连接重置
      }
      Store.I.lanAmane = '';
      Store.I.lanUser = '';
      Store.I.wanAmane = '';
      Store.I.wanUser = '';
      Store.I.serverId = '';
      await Store.I.clearAuthForSwitch();
      this.clearStackAndResetNavBar();
      this.draftLan = '';
      this.draftWan = '';
      this.draftLegacyUser = '';
      this.draftToken = '';
      this.manualAddr = '';
      this.activeUrl = '';
      this.activeServerId = '';
      this.activeWanHint = '';
      this.publicUsers = [];
      this.pickedUser = '';
      this.loginUser = '';
      this.loginPass = '';
      this.enterPickServer();
    } catch (_err) {
      this.toast('重置连接失败，请重试');
    } finally {
      this.resetting = false;
    }
  }

  private barH(): number {
    return this.topInset + 46;
  }

  // ==================== UI Builders ====================

  @Builder
  PickServerView() {
    Scroll() {
      Column({ space: 20 }) {
        Column().height(this.topInset + 24)

        // 品牌抬头（极简聚焦，零工程干扰）
        Column({ space: 10 }) {
          Image($r('app.media.startIcon'))
            .width(68)
            .height(68)
            .borderRadius(18)
            .objectFit(ImageFit.Contain)
            .backgroundColor(Theme.accentAlpha(0.10))
            .border({ width: 0.75, color: Theme.inkAlpha(0.35) })
            .shadow({ radius: 24, color: Theme.accentAlpha(0.28), offsetX: 0, offsetY: 8 })

          Text('连接 AVera')
            .fontSize(24)
            .fontWeight(FontWeight.Bold)
            .fontColor(Theme.TEXT)

          Text('选择局域网发现的服务器，或输入地址开始')
            .fontSize(13)
            .fontColor(Theme.TEXT_DIM)
        }
        .width('100%')
        .alignItems(HorizontalAlign.Center)
        .padding({ top: 8, bottom: 4 })

        // 局域网自动发现列表
        Column({ space: 10 }) {
          Row() {
            Text('局域网发现')
              .fontSize(12.5)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.TEXT_DIM)
            Blank()
            Row({ space: 6 }) {
              if (this.discovering) {
                LoadingProgress()
                  .width(14)
                  .height(14)
                  .color(Theme.ACCENT_INK)
              }
              Text(this.discovering ? '扫描中' : '重新扫描')
                .fontSize(12)
                .fontColor(Theme.ACCENT_INK)
            }
            .onClick(() => {
              this.runLanScan();
            })
          }
          .width('100%')
          .padding({ left: 4, right: 4 })

          if (this.discovered.length > 0) {
            Column({ space: 10 }) {
              ForEach(this.discovered, (srv: DiscoveredServer) => {
                Row({ space: 12 }) {
                  Stack({ alignContent: Alignment.Center }) {
                    SymbolGlyph($r('sys.symbol.wifi'))
                      .fontSize(18)
                      .fontColor([Theme.ACCENT_INK])
                  }
                  .width(42)
                  .height(42)
                  .borderRadius(12)
                  .backgroundColor(Theme.accentAlpha(0.16))
                  .border({ width: 0.5, color: Theme.inkAlpha(0.32) })

                  Column({ space: 3 }) {
                    Row({ space: 6 }) {
                      Text(srv.server_name)
                        .fontSize(15)
                        .fontWeight(FontWeight.Bold)
                        .fontColor(Theme.TEXT)
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                      if (srv.sandbox_mode) {
                        Text('沙盒')
                          .fontSize(10)
                          .fontColor(Theme.GOLD)
                          .padding({ left: 6, right: 6, top: 1.5, bottom: 1.5 })
                          .backgroundColor('#24F2C14E')
                          .borderRadius(6)
                      }
                    }
                    Text(`${this.shortHost(srv.url)} · ${srv.latency_ms}ms`)
                      .fontSize(11.5)
                      .fontColor(Theme.TEXT_FAINT)
                      .fontFeature('"tnum" 1')
                      .maxLines(1)
                      .textOverflow({ overflow: TextOverflow.Ellipsis })
                  }
                  .alignItems(HorizontalAlign.Start)
                  .layoutWeight(1)

                  SymbolGlyph($r('sys.symbol.chevron_right'))
                    .fontSize(14)
                    .fontColor([Theme.TEXT_DIM])
                }
                .width('100%')
                .padding(14)
                .backgroundColor(Theme.CARD)
                .border({ width: 0.75, color: Theme.inkAlpha(0.30) })
                .borderRadius(16)
                .onClick(() => {
                  this.pickDiscovered(srv);
                })
              }, (srv: DiscoveredServer) => `ds-${srv.server_id}-${srv.url}`)
            }
            .width('100%')
          } else {
            Row({ space: 10 }) {
              if (this.discovering) {
                LoadingProgress().width(16).height(16).color(Theme.ACCENT_INK)
              }
              Text(this.discovering ? '正在搜索同局域网内的 AVera 服务端…' : '暂未自动发现局域网服务端，可在下方直接输入地址')
                .fontSize(12)
                .fontColor(Theme.TEXT_FAINT)
                .layoutWeight(1)
            }
            .width('100%')
            .padding(16)
            .backgroundColor(Theme.CARD)
            .border({ width: 0.75, color: Theme.STROKE })
            .borderRadius(16)
          }
        }
        .width('100%')

        // 分割提示
        Row({ space: 10 }) {
          Row().height(0.5).layoutWeight(1).backgroundColor(Theme.STROKE)
          Text('或手动输入地址')
            .fontSize(11.5)
            .fontColor(Theme.TEXT_FAINT)
          Row().height(0.5).layoutWeight(1).backgroundColor(Theme.STROKE)
        }
        .width('100%')
        .alignItems(VerticalAlign.Center)

        // 手动输入单框 + 唯一主按钮「下一步」
        Column({ space: 12 }) {
          TextInput({ text: this.manualAddr, placeholder: 'http://192.168.x.x:8780 或 https://你的域名' })
            .height(48)
            .padding({ left: 14, right: 14 })
            .backgroundColor(Theme.CARD)
            .border({ width: 0.75, color: Theme.STROKE_HI })
            .borderRadius(14)
            .fontColor(Theme.TEXT)
            .fontSize(14)
            .placeholderColor(Theme.TEXT_FAINT)
            .caretColor(Theme.ACCENT_INK)
            .enterKeyType(EnterKeyType.Go)
            .onChange((v: string) => {
              this.manualAddr = v;
              if (this.step1Err.length > 0) {
                this.step1Err = '';
              }
            })
            .onSubmit(() => {
              this.connectManualServer();
            })

          if (this.step1Err.length > 0) {
            Text(this.step1Err)
              .fontSize(12)
              .fontColor(Theme.DANGER)
              .width('100%')
              .padding({ left: 4, right: 4 })
          }

          Button(this.probingAddr ? '正在连接…' : '下一步')
            .width('100%')
            .height(48)
            .backgroundColor(Color.Transparent)
            .linearGradient(Theme.ctaGradient())
            .fontColor(Theme.ON_ACCENT)
            .fontSize(15)
            .fontWeight(FontWeight.Medium)
            .borderRadius(24)
            .enabled(!this.probingAddr)
            .onClick(() => {
              this.connectManualServer();
            })
        }
        .width('100%')
      }
      .width('100%')
      .padding({ left: Theme.PAGE_PAD + 4, right: Theme.PAGE_PAD + 4, bottom: Theme.pageBottomSafe() + 16 })
    }
    .width('100%')
    .height('100%')
    .scrollBar(BarState.Off)
    .edgeEffect(EdgeEffect.Spring)
  }

  @Builder
  SignInView() {
    Scroll() {
      Column({ space: 20 }) {
        Column().height(this.topInset + 8)

        // 顶部单行栏：左「换服务器」· 右当前已连服务器胶囊
        Row({ space: 8 }) {
          Row({ space: 4 }) {
            SymbolGlyph($r('sys.symbol.chevron_left'))
              .fontSize(14)
              .fontColor([Theme.TEXT])
            Text('换服务器')
              .fontSize(13)
              .fontColor(Theme.TEXT)
          }
          .padding({ left: 10, right: 12, top: 7, bottom: 7 })
          .backgroundColor('#16FFFFFF')
          .border({ width: 0.5, color: Theme.STROKE_HI })
          .borderRadius(Theme.R_PILL)
          .onClick(() => {
            this.enterPickServer();
          })

          Blank()

          Row({ space: 6 }) {
            Row().width(6).height(6).borderRadius(3).backgroundColor('#45B075')
            Text(this.activeServerName)
              .fontSize(12)
              .fontColor(Theme.TEXT_DIM)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .constraintSize({ maxWidth: 165 })
          }
          .padding({ left: 10, right: 10, top: 6, bottom: 6 })
          .backgroundColor(Theme.CARD)
          .border({ width: 0.5, color: Theme.STROKE })
          .borderRadius(Theme.R_PILL)
        }
        .width('100%')
        .alignItems(VerticalAlign.Center)

        if (this.setupRequired) {
          // 首次启动：创建管理员账号
          Column({ space: 8 }) {
            Text('创建管理员账号')
              .fontSize(24)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
            Text('这是全新的 AVera 服务端，设置首个管理员账号后即可开始使用')
              .fontSize(12.5)
              .fontColor(Theme.TEXT_DIM)
              .textAlign(TextAlign.Center)
          }
          .width('100%')
          .alignItems(HorizontalAlign.Center)
          .padding({ top: 12 })

          Column({ space: 12 }) {
            TextInput({ text: this.loginUser, placeholder: '管理员用户名（如 admin）' })
              .height(48)
              .padding({ left: 14, right: 14 })
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE_HI })
              .borderRadius(14)
              .fontColor(Theme.TEXT)
              .fontSize(14)
              .placeholderColor(Theme.TEXT_FAINT)
              .onChange((v: string) => {
                this.loginUser = v;
              })
            TextInput({ text: this.loginPass, placeholder: '设置密码（至少 6 位）' })
              .type(InputType.Password)
              .height(48)
              .padding({ left: 14, right: 14 })
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE_HI })
              .borderRadius(14)
              .fontColor(Theme.TEXT)
              .fontSize(14)
              .placeholderColor(Theme.TEXT_FAINT)
              .onChange((v: string) => {
                this.loginPass = v;
              })
            TextInput({ text: this.setupConfirmPass, placeholder: '再次确认密码' })
              .type(InputType.Password)
              .height(48)
              .padding({ left: 14, right: 14 })
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.STROKE_HI })
              .borderRadius(14)
              .fontColor(Theme.TEXT)
              .fontSize(14)
              .placeholderColor(Theme.TEXT_FAINT)
              .onChange((v: string) => {
                this.setupConfirmPass = v;
              })
            if (this.loginErr.length > 0) {
              Text(this.loginErr)
                .fontSize(12)
                .fontColor(Theme.DANGER)
                .width('100%')
            }
            Button(this.loginBusy ? '正在初始化…' : '创建并进入 AVera')
              .width('100%')
              .height(48)
              .backgroundColor(Color.Transparent)
              .linearGradient(Theme.ctaGradient())
              .fontColor(Theme.ON_ACCENT)
              .fontSize(15)
              .fontWeight(FontWeight.Medium)
              .borderRadius(24)
              .enabled(!this.loginBusy)
              .onClick(() => {
                this.submitSetupAdmin();
              })
          }
          .width('100%')
        } else {
          // 正常登录态：Emby 级头像选人 / 密码输入
          Column({ space: 6 }) {
            Text(this.publicUsers.length > 0 && !this.manualLogin ? '选择账号登录' : '登录 AVera')
              .fontSize(24)
              .fontWeight(FontWeight.Bold)
              .fontColor(Theme.TEXT)
            Text(this.shortHost(this.activeUrl))
              .fontSize(12)
              .fontColor(Theme.TEXT_FAINT)
              .fontFeature('"tnum" 1')
          }
          .width('100%')
          .alignItems(HorizontalAlign.Center)
          .padding({ top: 10 })

          if (this.loadingUsers) {
            Row({ space: 8 }) {
              LoadingProgress().width(18).height(18).color(Theme.ACCENT_INK)
              Text('正在获取账号列表…').fontSize(12.5).fontColor(Theme.TEXT_DIM)
            }
            .width('100%')
            .justifyContent(FlexAlign.Center)
            .padding({ top: 12, bottom: 12 })
          } else if (this.publicUsers.length > 0 && !this.manualLogin) {
            // Emby 式大头像居中网格
            Flex({ wrap: FlexWrap.Wrap, justifyContent: FlexAlign.Center }) {
              ForEach(this.publicUsers, (u: PublicUserItem) => {
                Column({ space: 8 }) {
                  Stack({ alignContent: Alignment.Center }) {
                    if (u.avatar_url.length > 0) {
                      Image(u.avatar_url.startsWith('/') ? `${this.activeUrl}${u.avatar_url}` : u.avatar_url)
                        .width(66)
                        .height(66)
                        .borderRadius(33)
                        .objectFit(ImageFit.Cover)
                    } else {
                      Text(this.initialOf(u))
                        .fontSize(24)
                        .fontWeight(FontWeight.Bold)
                        .fontColor(this.pickedUser === u.username ? Theme.ON_ACCENT : Theme.ACCENT_INK)
                    }
                  }
                  .width(68)
                  .height(68)
                  .borderRadius(34)
                  .backgroundColor(this.pickedUser === u.username ? Theme.ACCENT : Theme.accentAlpha(0.18))
                  .border({
                    width: this.pickedUser === u.username ? 2.5 : 0.75,
                    color: this.pickedUser === u.username ? Theme.ACCENT_INK : Theme.STROKE_HI
                  })
                  .shadow(this.pickedUser === u.username
                    ? { radius: 18, color: Theme.accentAlpha(0.45), offsetX: 0, offsetY: 6 }
                    : { radius: 0, color: '#00000000', offsetX: 0, offsetY: 0 })

                  Text(u.display_name)
                    .fontSize(13)
                    .fontWeight(this.pickedUser === u.username ? FontWeight.Bold : FontWeight.Normal)
                    .fontColor(this.pickedUser === u.username ? Theme.TEXT : Theme.TEXT_DIM)
                    .maxLines(1)
                    .textOverflow({ overflow: TextOverflow.Ellipsis })
                    .constraintSize({ maxWidth: 82 })
                }
                .alignItems(HorizontalAlign.Center)
                .margin({ left: 10, right: 10, bottom: 12 })
                .onClick(() => {
                  Haptics.tap();
                  this.pickedUser = u.username;
                  this.loginUser = u.username;
                  this.loginPass = '';
                  this.loginErr = '';
                })
              }, (u: PublicUserItem) => `av-${u.id}-${u.username}-${this.pickedUser === u.username ? 1 : 0}`)

              // 「+ 其他账号」瓷砖（方便隐藏账号登录）
              Column({ space: 8 }) {
                Stack({ alignContent: Alignment.Center }) {
                  SymbolGlyph($r('sys.symbol.plus'))
                    .fontSize(22)
                    .fontColor([Theme.TEXT_DIM])
                }
                .width(68)
                .height(68)
                .borderRadius(34)
                .backgroundColor(Theme.CARD)
                .border({ width: 0.75, color: Theme.STROKE_HI })

                Text('其他账号')
                  .fontSize(12.5)
                  .fontColor(Theme.TEXT_DIM)
              }
              .alignItems(HorizontalAlign.Center)
              .margin({ left: 10, right: 10, bottom: 12 })
              .onClick(() => {
                this.manualLogin = true;
                this.loginUser = '';
                this.loginPass = '';
                this.loginErr = '';
              })
            }
            .width('100%')
          } else if (this.hiddenReason === 'wan_auto_hidden') {
            Text('当前为外网访问，已按安全策略隐藏成员列表，请手动输入账号密码')
              .fontSize(11.5)
              .fontColor(Theme.TEXT_FAINT)
              .textAlign(TextAlign.Center)
              .width('100%')
          }

          // 极简登录输入区：单密码框（或手输用户名+密码）+ 唯一全宽主按钮「登录」
          Column({ space: 12 }) {
            if (this.manualLogin || this.pickedUser.length === 0) {
              TextInput({ text: this.loginUser, placeholder: '用户名' })
                .height(48)
                .padding({ left: 14, right: 14 })
                .backgroundColor(Theme.CARD)
                .border({ width: 0.75, color: Theme.STROKE_HI })
                .borderRadius(14)
                .fontColor(Theme.TEXT)
                .fontSize(14.5)
                .placeholderColor(Theme.TEXT_FAINT)
                .caretColor(Theme.ACCENT_INK)
                .onChange((v: string) => {
                  this.loginUser = v;
                  this.loginErr = '';
                })
            }

            Row() {
              TextInput({
                text: this.loginPass,
                placeholder: !this.manualLogin && this.pickedUser.length > 0
                  ? `输入「${this.pickedDisplayName()}」的密码`
                  : '密码'
              })
                .type(this.showPass ? InputType.Normal : InputType.Password)
                .showPasswordIcon(false)
                .layoutWeight(1)
                .height(48)
                .backgroundColor(Color.Transparent)
                .fontColor(Theme.TEXT)
                .fontSize(14.5)
                .placeholderColor(Theme.TEXT_FAINT)
                .caretColor(Theme.ACCENT_INK)
                .enterKeyType(EnterKeyType.Done)
                .onChange((v: string) => {
                  this.loginPass = v;
                  this.loginErr = '';
                })
                .onSubmit(() => {
                  this.submitLogin();
                })
              Stack({ alignContent: Alignment.Center }) {
                SymbolGlyph(this.showPass ? $r('sys.symbol.eye_slash') : $r('sys.symbol.eye'))
                  .fontSize(17)
                  .fontColor([Theme.TEXT_DIM])
              }
              .width(42)
              .height(48)
              .onClick(() => {
                this.showPass = !this.showPass;
              })
            }
            .width('100%')
            .padding({ left: 6, right: 4 })
            .backgroundColor(Theme.CARD)
            .border({ width: 0.75, color: Theme.inkAlpha(0.35) })
            .borderRadius(14)

            if (this.loginErr.length > 0) {
              Text(this.loginErr)
                .fontSize(12)
                .fontColor(Theme.DANGER)
                .width('100%')
                .padding({ left: 10, right: 10, top: 8, bottom: 8 })
                .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
                .borderRadius(10)
            }

            Button(this.loginBusy ? '登录中…' : '登 录')
              .width('100%')
              .height(48)
              .backgroundColor(Color.Transparent)
              .linearGradient(Theme.ctaGradient())
              .fontColor(Theme.ON_ACCENT)
              .fontSize(15.5)
              .fontWeight(FontWeight.Medium)
              .borderRadius(24)
              .enabled(!this.loginBusy)
              .onClick(() => {
                this.submitLogin();
              })

            if (this.manualLogin && this.publicUsers.length > 0) {
              Text('← 返回头像选人')
                .fontSize(12.5)
                .fontColor(Theme.ACCENT_INK)
                .width('100%')
                .textAlign(TextAlign.Center)
                .padding({ top: 4, bottom: 4 })
                .onClick(() => {
                  this.manualLogin = false;
                  this.pickedUser = this.publicUsers[0].username;
                  this.loginUser = this.publicUsers[0].username;
                  this.loginErr = '';
                })
            }
          }
          .width('100%')

          // 次级折叠入口：8 位短码授权（按需展开，绝不喧宾夺主）
          Column({ space: 10 }) {
            Text(this.qrOpen ? '收起短码授权' : '不想输密码？使用 8 位短码快速授权 ›')
              .fontSize(12.5)
              .fontColor(Theme.TEXT_DIM)
              .padding({ top: 6, bottom: 6 })
              .onClick(() => {
                this.toggleQrLogin();
              })

            if (this.qrOpen) {
              Column({ space: 8 }) {
                if (this.qrCode.length > 0) {
                  Text(this.qrCode)
                    .fontSize(28)
                    .fontWeight(FontWeight.Bold)
                    .fontColor(Theme.ACCENT_INK)
                    .letterSpacing(5)
                    .fontFeature('"tnum" 1')
                }
                Text(this.qrStatus)
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_DIM)
                  .textAlign(TextAlign.Center)
                Text('刷新短码')
                  .fontSize(12)
                  .fontColor(Theme.ACCENT_INK)
                  .padding({ left: 12, right: 12, top: 5, bottom: 5 })
                  .backgroundColor(Theme.accentAlpha(0.16))
                  .borderRadius(Theme.R_PILL)
                  .onClick(() => {
                    this.requestQrCode();
                  })
              }
              .width('100%')
              .padding(16)
              .backgroundColor(Theme.CARD)
              .border({ width: 0.75, color: Theme.inkAlpha(0.32) })
              .borderRadius(16)
              .alignItems(HorizontalAlign.Center)
            }
          }
          .width('100%')
          .alignItems(HorizontalAlign.Center)
        }
      }
      .width('100%')
      .padding({ left: Theme.PAGE_PAD + 4, right: Theme.PAGE_PAD + 4, bottom: Theme.pageBottomSafe() + 16 })
    }
    .width('100%')
    .height('100%')
    .scrollBar(BarState.Off)
    .edgeEffect(EdgeEffect.Spring)
  }

  @Builder
  SettingsTitleBar() {
    Column() {
      Row({ space: 10 }) {
        GlassBack({
          mat: true,
          onTap: () => {
            router.back();
          }
        })
        PageTitle({ text: '服务器与网络', fs: 18 })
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

  private settingsTitleConfig(): NavigationCustomTitle {
    return {
      builder: () => {
        this.SettingsTitleBar();
      },
      height: this.barH()
    };
  }

  @Builder
  ModeChip(label: string, val: string) {
    Text(label)
      .layoutWeight(1)
      .height(34)
      .textAlign(TextAlign.Center)
      .fontSize(12.5)
      .fontWeight(this.draftMode === val ? FontWeight.Medium : FontWeight.Normal)
      .fontColor(this.draftMode === val ? Theme.ON_ACCENT : Theme.TEXT_DIM)
      .backgroundColor(this.draftMode === val ? Theme.ACCENT : Color.Transparent)
      .borderRadius(Theme.R_PILL)
      .onClick(() => {
        this.draftMode = val;
      })
  }

  @Builder
  ConnectedSettingsView() {
    Navigation(this.navStack) {
      Stack({ alignContent: Alignment.Top }) {
        SettingsAmbientGlow()

        Scroll() {
          Column({ space: 14 }) {
            Column().height(this.barH() + 6)

            // 1. 当前连接概览 + 快捷切账号 / 换服务器
            Column({ space: 12 }) {
              Row({ space: 10 }) {
                Row()
                  .width(8)
                  .height(8)
                  .borderRadius(4)
                  .backgroundColor(Store.I.onWan ? '#F4C97E' : '#45B075')
                Column({ space: 2 }) {
                  Text(`${Store.I.onWan ? '外网已连接' : '局域网已连接'}${this.pingMs > 0 ? ` · ${this.pingMs}ms` : ''}`)
                    .fontSize(14.5)
                    .fontWeight(FontWeight.Bold)
                    .fontColor(Theme.TEXT)
                  Text(`${this.curDisplayName || this.curUserName || '当前账号'} · ${this.shortHost(this.currentSavedBase())}`)
                    .fontSize(11.5)
                    .fontColor(Theme.TEXT_FAINT)
                    .maxLines(1)
                    .textOverflow({ overflow: TextOverflow.Ellipsis })
                }
                .alignItems(HorizontalAlign.Start)
                .layoutWeight(1)

                Text(this.testing ? '测速中' : '测速')
                  .fontSize(11.5)
                  .fontColor(Theme.ACCENT_INK)
                  .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                  .backgroundColor(Theme.accentAlpha(0.16))
                  .borderRadius(Theme.R_PILL)
                  .onClick(() => {
                    this.quickPingCurrent();
                  })
              }
              .width('100%')
              .alignItems(VerticalAlign.Center)

              Row({ space: 8 }) {
                Button('切换账号')
                  .layoutWeight(1)
                  .height(36)
                  .backgroundColor(Theme.CARD_HI)
                  .border({ width: 0.75, color: Theme.STROKE_HI })
                  .borderRadius(18)
                  .fontColor(Theme.TEXT)
                  .fontSize(12.5)
                  .onClick(() => {
                    this.enterSignIn(this.currentSavedBase(), 'AVera 服务端', Store.I.serverId, false);
                  })
                Button('切换服务器')
                  .layoutWeight(1)
                  .height(36)
                  .backgroundColor(Theme.CARD_HI)
                  .border({ width: 0.75, color: Theme.STROKE_HI })
                  .borderRadius(18)
                  .fontColor(Theme.TEXT)
                  .fontSize(12.5)
                  .onClick(() => {
                    this.enterPickServer();
                  })
              }
              .width('100%')
            }
            .width('100%')
            .padding(14)
            .backgroundColor(Theme.CARD)
            .border({ width: 0.75, color: Theme.inkAlpha(0.30) })
            .borderRadius(18)

            // 2. 双线自动切换（局域网 + 外网备用）
            Column({ space: 12 }) {
              Text('双线自动切换')
                .fontSize(14)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.TEXT)
                .width('100%')

              Row({ space: 4 }) {
                this.ModeChip('自动', MODE_AUTO)
                this.ModeChip('仅局域网', MODE_LAN)
                this.ModeChip('仅外网', MODE_WAN)
              }
              .width('100%')
              .padding(4)
              .backgroundColor('#141114')
              .border({ width: 0.5, color: Theme.STROKE })
              .borderRadius(Theme.R_PILL)

              Column({ space: 5 }) {
                Text('局域网地址')
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_DIM)
                TextInput({ text: this.draftLan, placeholder: 'http://192.168.x.x:8780' })
                  .height(42)
                  .backgroundColor('#141114')
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(12)
                  .fontColor(Theme.TEXT)
                  .fontSize(13.5)
                  .placeholderColor(Theme.TEXT_FAINT)
                  .onChange((v: string) => {
                    this.draftLan = v;
                  })
              }
              .width('100%')
              .alignItems(HorizontalAlign.Start)

              Column({ space: 5 }) {
                Text('外网备用地址（选填，出门自动切换）')
                  .fontSize(11.5)
                  .fontColor(Theme.TEXT_DIM)
                TextInput({ text: this.draftWan, placeholder: 'https://your-domain.example' })
                  .height(42)
                  .backgroundColor('#141114')
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(12)
                  .fontColor(Theme.TEXT)
                  .fontSize(13.5)
                  .placeholderColor(Theme.TEXT_FAINT)
                  .onChange((v: string) => {
                    this.draftWan = v;
                  })
              }
              .width('100%')
              .alignItems(HorizontalAlign.Start)

              if (this.netTip.length > 0) {
                Text(this.netTip)
                  .fontSize(11.5)
                  .fontColor(this.netTipOk ? '#8EE6B4' : Theme.DANGER)
                  .width('100%')
              }

              Button('保存网络设置')
                .width('100%')
                .height(42)
                .backgroundColor(Color.Transparent)
                .linearGradient(Theme.ctaGradient())
                .fontColor(Theme.ON_ACCENT)
                .fontSize(13.5)
                .fontWeight(FontWeight.Medium)
                .borderRadius(21)
                .onClick(() => {
                  this.saveNetworkSettings();
                })
            }
            .width('100%')
            .padding(14)
            .backgroundColor(Theme.CARD)
            .border({ width: 0.75, color: Theme.STROKE })
            .borderRadius(18)

            // 3. 为其他设备批准 8 位短码登录
            Column({ space: 10 }) {
              Text('为 Web / 桌面端授权登录')
                .fontSize(13.5)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.TEXT)
                .width('100%')

              Row({ space: 8 }) {
                TextInput({ text: this.approveInput, placeholder: '输入对方屏幕上的 8 位短码' })
                  .layoutWeight(1)
                  .height(40)
                  .backgroundColor('#141114')
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(12)
                  .fontColor(Theme.TEXT)
                  .fontSize(13)
                  .placeholderColor(Theme.TEXT_FAINT)
                  .onChange((v: string) => {
                    this.approveInput = v;
                  })
                Button(this.approveBusy ? '授权中' : '批准')
                  .height(40)
                  .padding({ left: 16, right: 16 })
                  .backgroundColor(Theme.accentAlpha(0.20))
                  .border({ width: 0.75, color: Theme.inkAlpha(0.42) })
                  .borderRadius(12)
                  .fontColor(Theme.ACCENT_INK)
                  .fontSize(13)
                  .enabled(!this.approveBusy)
                  .onClick(() => {
                    this.doApprovePeerQr();
                  })
              }
              .width('100%')
            }
            .width('100%')
            .padding(14)
            .backgroundColor(Theme.CARD)
            .border({ width: 0.75, color: Theme.STROKE })
            .borderRadius(18)

            // 4. 高级与诊断（默认折叠，不干扰日常使用）
            Column({ space: 10 }) {
              Row() {
                Text('高级选项与诊断')
                  .fontSize(13)
                  .fontColor(Theme.TEXT_DIM)
                  .layoutWeight(1)
                SymbolGlyph(this.advOpen ? $r('sys.symbol.chevron_up') : $r('sys.symbol.chevron_down'))
                  .fontSize(13)
                  .fontColor([Theme.TEXT_FAINT])
              }
              .width('100%')
              .onClick(() => {
                this.advOpen = !this.advOpen;
              })

              if (this.advOpen) {
                SettingsRowDivider({ indent: 0 })

                Column({ space: 6 }) {
                  Text('独立用户数据服务（仅旧双端口部署需填，AVera 留空）')
                    .fontSize(11)
                    .fontColor(Theme.TEXT_FAINT)
                  TextInput({ text: this.draftLegacyUser, placeholder: '默认留空' })
                    .height(38)
                    .backgroundColor('#141114')
                    .border({ width: 0.75, color: Theme.STROKE })
                    .borderRadius(10)
                    .fontColor(Theme.TEXT)
                    .fontSize(12.5)
                    .placeholderColor(Theme.TEXT_FAINT)
                    .onChange((v: string) => {
                      this.draftLegacyUser = v;
                    })
                }
                .width('100%')
                .alignItems(HorizontalAlign.Start)

                Column({ space: 6 }) {
                  Text('当前会话凭据（HUKS 硬件钥匙串加密托管）')
                    .fontSize(11)
                    .fontColor(Theme.TEXT_FAINT)
                  Row() {
                    TextInput({ text: this.draftToken, placeholder: '自动管理，无需手动填写' })
                      .type(this.showToken ? InputType.Normal : InputType.Password)
                      .showPasswordIcon(false)
                      .layoutWeight(1)
                      .height(38)
                      .backgroundColor(Color.Transparent)
                      .fontColor(Theme.TEXT)
                      .fontSize(12)
                      .onChange((v: string) => {
                        this.draftToken = v;
                      })
                    Stack({ alignContent: Alignment.Center }) {
                      SymbolGlyph(this.showToken ? $r('sys.symbol.eye_slash') : $r('sys.symbol.eye'))
                        .fontSize(15)
                        .fontColor([Theme.TEXT_DIM])
                    }
                    .width(34)
                    .height(38)
                    .onClick(() => {
                      this.showToken = !this.showToken;
                    })
                  }
                  .width('100%')
                  .backgroundColor('#141114')
                  .border({ width: 0.75, color: Theme.STROKE })
                  .borderRadius(10)
                }
                .width('100%')
                .alignItems(HorizontalAlign.Start)

                Row({ space: 8 }) {
                  Text(this.crashText)
                    .fontSize(11.5)
                    .fontColor(Theme.TEXT_FAINT)
                    .layoutWeight(1)
                  Text('上报')
                    .fontSize(11.5)
                    .fontColor(Theme.ACCENT_INK)
                    .onClick(() => {
                      this.uploadCrash();
                    })
                  Text('清理')
                    .fontSize(11.5)
                    .fontColor(Theme.TEXT_DIM)
                    .onClick(() => {
                      this.clearCrash();
                    })
                }
                .width('100%')

                Button('退出登录并清空本机连接配置')
                  .width('100%')
                  .height(38)
                  .backgroundColor('#1EFF5A5A')
                  .border({ width: 0.75, color: '#44FF5A5A' })
                  .borderRadius(19)
                  .fontColor(Theme.DANGER)
                  .fontSize(12.5)
                  .onClick(() => {
                    this.resetAllConnection();
                  })
              }
            }
            .width('100%')
            .padding(14)
            .backgroundColor(Theme.CARD)
            .border({ width: 0.75, color: Theme.STROKE })
            .borderRadius(18)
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
    .title(this.settingsTitleConfig(), { barStyle: BarStyle.STACK })
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
  }

  build() {
    Stack({ alignContent: Alignment.Top }) {
      if (this.step === 'settings') {
        this.ConnectedSettingsView()
      } else {
        SettingsAmbientGlow()
        if (this.step === 'pick_server') {
          this.PickServerView()
        } else {
          this.SignInView()
        }
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG)
    .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
