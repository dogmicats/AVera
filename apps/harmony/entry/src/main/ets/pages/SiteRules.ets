import { common } from '@kit.AbilityKit';
import { fileIo, picker } from '@kit.CoreFileKit';
import { util } from '@kit.ArkTS';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { httpGet, httpPost, HttpError } from '../common/Http';
import { GlassBack, PageTitle } from '../view/GlassKit';
import { setPageFullScreen } from '../common/PageFullscreen';

interface LaunchRules { group?: string; focus?: string; }
interface SiteRule {
  id: string;
  name: string;
  version: number;
  origin: string;
  uses: string[];
  note: string;
  fingerprint: string;
  author: string;
  base: string;
  bundled: boolean;
  builtin_origin: string;
  installed: boolean;
  paused: boolean;
  can_unpin: boolean;
  custom_origin: boolean;
  declared_origin: string;
  can_rollback: boolean;
  previous_version: number;
  previous_origin: string;
}
interface SiteProposal {
  id: string;
  name: string;
  version: number;
  origin: string;
  uses: string[];
  note: string;
  author: string;
  via: string;
  fingerprint: string;
  known: boolean;
  from_origin: string;
  from_version: number;
  changes: string[];
  message: string;
  digest: string;
  base: string;
  probe: string;
  routes?: Record<string, string>;
  markers?: Record<string, string>;
}
interface Publisher { id: string; host: string; fingerprint: string; author: string; }
interface Trial { id: string; base: string; origin: string; message: string; receipt: string; }
interface SiteData {
  items: SiteRule[];
  pending: SiteProposal[];
  issues: string[];
  feeds: Publisher[];
  offers: Publisher[];
  message: string;
  trial?: Trial;
}
interface Change {
  site?: string;
  action?: string;
  base?: string;
  origin?: string;
  digest?: string;
  fingerprint?: string;
  id?: string;
  address?: string;
  follow?: boolean;
  content?: string;
  receipt?: string;
}
interface Notice { detail?: string; }

function adjusted(item: SiteRule): boolean {
  return item.installed || item.custom_origin || item.paused || item.can_rollback || item.can_unpin;
}

function revisions(values: Record<string, string> | undefined, label: string): string[] {
  if (!values) { return []; }
  const rows: string[] = [];
  for (const key of Object.keys(values)) {
    rows.push(label + key + ' → ' + values[key]);
  }
  return rows;
}

const GROUPS: string[] = ['全部', '短剧', '追更查缺', '资源嗅探', '刮削', '演员', '站外网红', '字幕', '预告', '已调整'];

function groupLabel(name: string): string {
  if (name === '资源嗅探') { return '找片源'; }
  if (name === '站外网红') { return '国产/网黄'; }
  return name;
}

function hostLabel(address: string): string {
  return address ? address.replace(/^https:\/\//, '') : '未安装';
}

export function ruleError(err: HttpError): string {
  if (err.code === 401 || err.code === 403) { return '请用管理员账号重新登录。'; }
  if (err.code === 404) { return '当前服务器尚未提供站点规则管理。'; }
  if (err.code === 409) {
    try {
      const detail = (JSON.parse(err.message) as Notice).detail;
      if (detail && /^[\u4e00-\u9fff][^<>\n]{1,150}$/.test(detail)) { return detail; }
    } catch (_) {}
  }
  return '没有收到确认，请刷新后核对当前状态。';
}

@Entry
@Component
struct SiteRules {
  @StorageProp('amaneTopInset') topInset: number = 30;
  @StorageProp('averaUserRole') @Watch('onSessionChange') role: string = '';
  @StorageProp('averaUserName') @Watch('onSessionChange') account: string = '';
  @State data: SiteData | undefined = undefined;
  @State busy: boolean = false;
  @State info: string = '';
  @State error: string = '';
  @State group: string = '全部';
  @State expanded: string = '';
  @State query: string = '';
  @State focusSite: string = '';
  @State review: string = '';
  @State editing: boolean = false;
  @State address: string = '';
  @State channel: string = '';
  @State channelsOpen: boolean = false;
  @State revision: number = 0;
  private session: AccountSession = Store.I.captureSession();
  private alive: boolean = true;
  private scroll: Scroller = new Scroller();

  aboutToAppear(): void {
    setPageFullScreen(this.getUIContext().getHostContext() as common.UIAbilityContext, true);
    const entry = this.getUIContext().getRouter().getParams() as LaunchRules;
    if (entry?.group && GROUPS.includes(entry.group)) { this.group = entry.group; }
    if (entry?.focus) { this.expanded = entry.focus; this.focusSite = entry.focus; }
    this.request();
  }

  aboutToDisappear(): void { this.alive = false; }

  private current(): boolean {
    return this.alive && Store.I.ready && !!Store.I.token && Store.I.isSessionCurrent(this.session);
  }

  private onSessionChange(): void {
    if (!this.current() || !Store.I.isAdmin()) {
      this.data = undefined;
      this.busy = false;
      this.info = '';
      this.error = '账号已变化，请重新打开。';
    }
  }

  private async request(route: string = '', input: Change = {}): Promise<void> {
    if (this.busy) { return; }
    if (!this.current() || !Store.I.isAdmin()) {
      this.error = '请用管理员账号登录。';
      return;
    }
    this.busy = true;
    this.error = '';
    this.info = route === '/check' ? '正在检查更新…' : '正在核对站点…';
    const url = Store.I.user + '/api/v1/site-rules' + route;
    try {
      const raw: string = route ? await httpPost(url, Store.I.token, JSON.stringify(input), 35000)
        : await httpGet(url, Store.I.token);
      if (!this.current()) { return; }
      const state = JSON.parse(raw) as SiteData;
      if (!Array.isArray(state.items) || !Array.isArray(state.pending) || !Array.isArray(state.feeds)
        || !Array.isArray(state.offers) || !Array.isArray(state.issues)) {
        throw new Error('invalid');
      }
      this.data = state;
      this.revision++;
      this.info = state.message || '';
      if (route === '/check' && (input.content || input.address)) {
        this.group = '全部';
        this.query = '';
        this.focusSite = '';
      }
      if ((route === '/address' && input.receipt) ||
        (route === '/decide' && input.action !== 'test' && input.action !== 'dismiss')) {
        this.editing = false;
        this.address = '';
        this.expanded = input.site || '';
        this.review = '';
        AppStorage.setOrCreate('averaSiteRulesEpoch', Date.now());
      }
      if (route === '/subscription') { this.channel = ''; }
    } catch (err) {
      if (!this.current()) { return; }
      if (err instanceof HttpError && (err.code === 401 || err.code === 403)) { this.data = undefined; }
      this.info = '';
      this.error = err instanceof HttpError ? ruleError(err) : '暂时读不到站点信息，请刷新后核对。';
    } finally {
      if (this.current()) { this.busy = false; }
    }
  }

  private async pick(): Promise<void> {
    try {
      const opts = new picker.DocumentSelectOptions();
      opts.maxSelectNumber = 1;
      opts.fileSuffixFilters = ['.json'];
      const ctx = this.getUIContext().getHostContext() as common.UIAbilityContext;
      const uris: string[] = await new picker.DocumentViewPicker(ctx).select(opts);
      if (!uris?.length || !this.current() || this.busy) { return; }
      const file = fileIo.openSync(uris[0], fileIo.OpenMode.READ_ONLY);
      try {
        const size: number = fileIo.statSync(file.fd).size;
        if (size < 1 || size > 262144) { this.error = '请选择不超过 256 KB 的签名规则包。'; return; }
        const buf: ArrayBuffer = new ArrayBuffer(size);
        if (fileIo.readSync(file.fd, buf) !== size) { throw new Error('incomplete'); }
        const body: string = util.TextDecoder.create('utf-8').decodeToString(new Uint8Array(buf));
        this.request('/check', { content: body });
      } finally {
        fileIo.closeSync(file);
      }
    } catch (_) {
      if (this.current()) { this.error = '无法读取这个文件，请重新选择。'; }
    }
  }

  private ask(label: string, message: string, yes: () => void): void {
    this.getUIContext().showAlertDialog({
      title: label,
      message: message,
      primaryButton: { value: '取消', action: () => {} },
      secondaryButton: { value: '确认' + label, action: () => { if (this.current()) { yes(); } } }
    });
  }

  private control(item: SiteRule, action: string, title: string): void {
    const target: string = action === 'clear-address' ? item.declared_origin :
      action === 'rollback' ? item.previous_origin : action === 'reset' ? item.builtin_origin : item.origin;
    const intro: string = target && target !== item.origin ? '将改用 ' + target + '。\n' : '';
    const body: string = action === 'unpin' ? '解除签名绑定并清除可切回的旧规则。下次安装前请核对新签名。'
      : '此操作对全服生效，其他站点和个人追更保留。';
    this.ask(title, item.name + '\n' + intro + body, () => {
      this.request('/decide', { site: item.id, base: item.base, action: action });
    });
  }

  private decide(item: SiteProposal, action: string): void {
    this.request('/decide', { site: item.id, base: item.base, action: action,
      digest: item.digest, fingerprint: item.fingerprint });
  }

  private subscribe(item: Publisher, follow: boolean): void {
    this.ask(follow ? '订阅' : '停止订阅', item.host + '\n' +
      (follow ? '每 12 小时只检查，不自动替换。' : '已安装的规则仍可使用。'), () => {
      this.request('/subscription', { id: item.id, fingerprint: item.fingerprint, follow: follow });
    });
  }

  private selectGroup(group: string): void {
    this.focusSite = '';
    this.expanded = '';
    this.address = '';
    this.editing = false;
    this.group = group;
  }

  private filtered(): SiteRule[] {
    if (!this.data) { return []; }
    const term = this.query.trim().toLowerCase();
    return this.data.items.filter((item: SiteRule) => {
      if (this.focusSite) { return item.id === this.focusSite; }
      const match = this.group === '已调整' ? adjusted(item) :
        this.group === '全部' || item.uses.some((u: string) => u.includes(this.group));
      return match && (item.name + item.origin + item.uses.join(' ')).toLowerCase().includes(term);
    });
  }

  private proposals(): SiteProposal[] {
    if (!this.data) { return []; }
    const term = this.query.trim().toLowerCase();
    const current = this.data.items;
    return this.data.pending.filter((it: SiteProposal) => {
      if (this.focusSite) { return it.id === this.focusSite; }
      const match = this.group === '已调整'
        ? current.some((row: SiteRule) => row.id === it.id && adjusted(row))
        : this.group === '全部' || it.uses.some((u: string) => u.includes(this.group));
      return match && (it.name + it.origin + it.uses.join(' ')).toLowerCase().includes(term);
    });
  }

  private host(): string {
    const value: string = this.address.toLowerCase().trim().replace(/\/+$/, '');
    return value && !value.includes('://') ? 'https://' + value : value;
  }

  private matched(item: SiteRule): boolean {
    const trial = this.data?.trial;
    return !!trial && trial.id === item.id && trial.base === item.base && trial.origin === this.host();
  }

  @Builder
  Action(label: string, lit: boolean, run: () => void) {
    Text(label).fontSize(13).fontWeight(lit ? FontWeight.Medium : FontWeight.Normal)
      .fontColor(lit ? Theme.ACCENT_INK : Theme.TEXT).textAlign(TextAlign.Center)
      .constraintSize({ minHeight: 40, maxWidth: '100%' }).padding({ left: 13, right: 13, top: 8, bottom: 8 })
      .backgroundColor(lit ? Theme.ACCENT_SOFT : Theme.CARD).borderRadius(Theme.R_PILL)
      .border({ width: 0.75, color: lit ? Theme.STROKE_HI : Theme.STROKE })
      .margin({ right: 6, bottom: 6 }).enabled(!this.busy).opacity(this.busy ? 0.55 : 1)
      .onClick(run)
  }

  @Builder
  Hint(value: string, alert: boolean = false) {
    Text(value).fontSize(13).lineHeight(19).width('100%').fontColor(alert ? Theme.GOLD : Theme.TEXT_DIM)
  }

  @Builder
  Revision(item: SiteProposal) {
    Column({ space: 8 }) {
      Text(item.name + (item.from_version ? ' · v' + item.from_version + ' → v' : ' · 新站点 v') + item.version)
        .fontWeight(FontWeight.Bold).fontColor(Theme.TEXT).fontSize(16)
      this.Hint((item.from_origin && item.from_origin !== item.origin ? hostLabel(item.from_origin) + ' → ' : '')
        + hostLabel(item.origin))
      Text(item.note).fontSize(14).fontColor(Theme.TEXT)
      this.Hint(item.changes.join('、') + ' · ' + item.uses.join('、'))
      if (this.review === item.digest) {
        this.Hint(item.author + ' · ' + (item.known ? '签名一致' : '请核对维护者指纹') + '\n' + item.fingerprint)
        this.Hint('来自 ' + item.via + ' · 试读 ' + item.probe)
        ForEach(revisions(item.routes, '访问路径 · '), (text: string) => { this.Hint(text) })
        ForEach(revisions(item.markers, '页面标记 · '), (text: string) => { this.Hint(text) })
        if (item.origin !== item.from_origin) {
          this.Hint('请核对新域名。全服已启用的相关查询会转至新站，账号凭据不会转交。', true)
        }
        this.Hint('只试读公开页面。更新前会再次核对，通过才生效。')
      }
      if (item.message) { this.Hint(item.message) }
      Flex({ wrap: FlexWrap.Wrap }) {
        if (this.review === item.digest) {
          this.Action(item.from_version ? '试读并更新' : '试读并添加', true, () => { this.decide(item, 'apply'); })
          this.Action('仅试读', false, () => { this.decide(item, 'test'); })
          this.Action('收起', false, () => { this.review = ''; })
        } else {
          this.Action('查看修订', true, () => { this.review = item.digest; })
        }
        this.Action('暂时略过', false, () => { this.decide(item, 'dismiss'); })
      }.width('100%')
    }.width('100%').padding(14).alignItems(HorizontalAlign.Start)
      .backgroundColor(Theme.CARD).borderRadius(Theme.R_CARD)
      .border({ width: 0.75, color: Theme.STROKE_HI })
  }

  private rollbackLabel(item: SiteRule): string {
    if (!item.previous_version) { return '撤回添加'; }
    return (item.previous_version > item.version ? '重新使用 v' : '退回 v') + item.previous_version;
  }

  @Builder
  SiteCard(item: SiteRule) {
    Column({ space: 8 }) {
      Row({ space: 8 }) {
        Column({ space: 4 }) {
          Text(item.name).fontSize(15).fontWeight(FontWeight.Medium).fontColor(Theme.TEXT)
          Text(hostLabel(item.origin)).fontColor(Theme.TEXT_DIM).fontSize(13)
        }.alignItems(HorizontalAlign.Start).layoutWeight(1)
        Text(item.paused ? '已停用' : item.custom_origin ? '已换址' : item.installed ? 'v' + item.version
          : item.version ? '内置' : '已移除').fontSize(12).fontColor(Theme.ACCENT_INK)
        Text(this.expanded === item.id ? '收起' : '管理').fontSize(13).fontColor(Theme.TEXT)
      }.width('100%').constraintSize({ minHeight: 46 })
        .onClick(() => {
          if (this.busy) { return; }
          this.expanded = this.expanded === item.id ? '' : item.id;
          this.editing = false;
          this.address = '';
        })
      if (this.expanded === item.id) {
        this.Hint(item.uses.join('、') + ' · ' + item.note)
        if (item.installed) { this.Hint(item.author + ' · ' + item.fingerprint) }
        if (item.custom_origin) { this.Hint('原地址 · ' + item.declared_origin) }
        Flex({ wrap: FlexWrap.Wrap }) {
          if (!item.paused && item.version) {
            this.Action(this.editing ? '取消换址' : '更换域名', false, () => { this.editing = !this.editing; })
          }
          if (item.custom_origin) {
            this.Action('恢复原地址', false, () => { this.control(item, 'clear-address', '恢复原地址'); })
          }
          if (item.can_rollback) {
            this.Action(this.rollbackLabel(item), false, () => { this.control(item, 'rollback', this.rollbackLabel(item)); })
          }
          if (item.can_unpin) {
            this.Action('更换维护者', false, () => { this.control(item, 'unpin', '更换维护者'); })
          }
          if (item.installed && (!item.can_rollback || item.previous_version !== (item.bundled ? 1 : 0) ||
            item.previous_origin !== item.builtin_origin)) {
            this.Action(item.bundled ? '恢复内置' : '移除站点', false,
              () => { this.control(item, 'reset', item.bundled ? '恢复内置' : '移除站点'); })
          }
          if (item.id.startsWith('drama.') && item.version > 0) {
            this.Action(item.paused ? '恢复使用' : '停用', false, () => {
              this.control(item, item.paused ? 'resume' : 'pause', item.paused ? '恢复使用' : '停用');
            })
          }
        }.width('100%')
        if (this.editing && item.version && !item.paused) {
          TextInput({ placeholder: '新域名，默认使用 HTTPS', text: this.address })
            .maxLength(280).fontSize(14).fontColor(Theme.TEXT).backgroundColor(Theme.BG)
            .placeholderColor(Theme.TEXT_DIM).onChange((s: string) => { this.address = s; }).enabled(!this.busy)
          if (this.matched(item)) {
            this.Hint(this.data?.trial?.message || '')
            this.Hint('请确认 ' + this.host() + ' 属于原站。全服相关查询会改用此地址，账号凭据不会转交。', true)
            this.Action('确认换址', true, () => {
              this.request('/address', { site: item.id, base: item.base, origin: this.host(), receipt: this.data?.trial?.receipt });
            })
          } else {
            this.Hint('只换域名可在这里试读。页面结构变化请检查更新。')
            this.Action('试读新地址', true, () => {
              if (this.host()) { this.request('/address', { site: item.id, base: item.base, origin: this.host() }); }
            })
          }
        }
        if (this.error) { this.Hint(this.error, true) }
      }
    }.width('100%').padding(12).alignItems(HorizontalAlign.Start)
      .backgroundColor(Theme.CARD).borderRadius(Theme.R_CARD)
      .border({ width: 0.75, color: Theme.STROKE })
  }

  @Builder
  Channels() {
    Column({ space: 8 }) {
      Text('订阅与离线更新' + (this.channelsOpen ? ' －' : ' ＋')).fontColor(Theme.TEXT).fontSize(14)
        .fontWeight(FontWeight.Medium).height(42).width('100%')
        .onClick(() => { this.channelsOpen = !this.channelsOpen; })
      if (this.channelsOpen && this.data) {
        this.Hint('订阅后每 12 小时检查一次。只提示，不自动替换。')
        ForEach(this.data.feeds, (item: Publisher) => {
          this.Hint(item.host + ' · ' + item.author + '\n' + item.fingerprint)
          this.Action('停止订阅', false, () => { this.subscribe(item, false); })
        }, (item: Publisher) => item.id)
        TextInput({ text: this.channel, placeholder: '维护者提供的 HTTPS 规则地址' })
          .fontSize(13).maxLength(360).backgroundColor(Theme.BG).fontColor(Theme.TEXT)
          .placeholderColor(Theme.TEXT_DIM).onChange((s: string) => { this.channel = s; }).enabled(!this.busy)
        Flex({ wrap: FlexWrap.Wrap }) {
          this.Action('检查地址', false, () => {
            if (this.channel.trim()) { this.request('/check', { address: this.channel.trim() }); }
          })
          this.Action('打开规则包', false, () => { this.pick(); })
        }.width('100%')
        ForEach(this.data.offers, (item: Publisher) => {
          this.Hint(item.host + ' · ' + item.author + '\n请独立核对维护者指纹\n' + item.fingerprint)
          this.Action('订阅这位维护者', true, () => { this.subscribe(item, true); })
        }, (item: Publisher) => item.id)
      }
    }.alignItems(HorizontalAlign.Start).width('100%').padding({ left: 12, right: 12, bottom: 4 })
      .backgroundColor(Theme.CARD).borderRadius(Theme.R_CARD)
  }

  build() {
    Column() {
      Row({ space: 8 }) {
        GlassBack({ mat: true, onTap: () => { this.getUIContext().getRouter().back(); } })
        PageTitle({ text: '站点网址修复', fs: 18 })
        Blank()
        this.Action('检查更新', true, () => { this.request('/check'); })
      }.height(52).padding({ left: 8, right: 8 }).width('100%')
      if (this.error || this.info) {
        Row({ space: 8 }) {
          Text(this.error || this.info).layoutWeight(1).fontSize(13).lineHeight(19)
            .fontColor(this.error ? Theme.GOLD : Theme.ACCENT_INK)
          if (this.error) { this.Action('刷新', false, () => { this.request(); }) }
        }.width('100%').padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, bottom: 8 })
      }
      Scroll(this.scroll) {
        Column({ space: 10 }) {
          if (this.data) {
            ForEach(this.data.issues, (msg: string) => { this.Hint(msg, true) })
            this.Channels()
            ForEach(this.proposals(), (item: SiteProposal) => {
              this.Revision(item)
            }, (item: SiteProposal) => item.digest + this.revision)
            if (this.focusSite) {
              this.Action('查看所有站点', false, () => { this.selectGroup('全部'); })
            } else {
              TextInput({ text: this.query, placeholder: '搜索站点、地址或功能' })
                .maxLength(80).fontSize(14).fontColor(Theme.TEXT).backgroundColor(Theme.CARD)
                .placeholderColor(Theme.TEXT_DIM).onChange((s: string) => { this.query = s; })
              Flex({ wrap: FlexWrap.Wrap }) {
                ForEach(GROUPS, (name: string) => {
                  this.Action(groupLabel(name), this.group === name, () => { this.selectGroup(name); })
                }, (name: string) => name)
              }.width('100%')
            }
            ForEach(this.filtered(), (item: SiteRule) => {
              this.SiteCard(item)
            }, (item: SiteRule) => item.id + ':' + this.revision)
            if (!this.filtered().length) { this.Hint('没有符合条件的站点。') }
            this.Hint('站点规则只管理公开地址。网盘、媒体服务器、账号和模型服务请在原处核对。')
          }
        }.width('100%').alignItems(HorizontalAlign.Start)
          .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 5, bottom: Theme.pageBottomSafe() })
      }.width('100%').layoutWeight(1).scrollBar(BarState.Off)
    }.width('100%').height('100%').backgroundColor(Theme.BG).padding({ top: this.topInset })
      .expandSafeArea([SafeAreaType.SYSTEM], [SafeAreaEdge.TOP, SafeAreaEdge.BOTTOM])
  }
}
