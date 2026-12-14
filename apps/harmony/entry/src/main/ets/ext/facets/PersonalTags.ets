import { router } from '@kit.ArkUI';
import { BusinessError } from '@kit.BasicServicesKit';
import { dropPageCache, httpGet, httpPost } from '../../common/Http';
import { AccountSession, Store } from '../../common/Store';
import { Theme } from '../../common/Theme';
import { FacetItem, FacetParams, emptyFacet } from './FacetTypes';

export interface PersonalTagItem {
  id: number;
  name: string;
}

interface PersonalTagsPayload {
  items: PersonalTagItem[];
  common: string[];
}

interface PersonalTagMutationBody {
  name: string;
  present: boolean;
}

interface PersonalTagErrorState {
  name: string;
  present: boolean;
  source: string;
  message: string;
}

const MAX_PERSONAL_TAG_LEN: number = 64;
const MAX_SAFE_INT: number = 9007199254740991;

function isPositiveSafeInt(v: number): boolean {
  return typeof v === 'number' && isFinite(v) && v > 0 && Math.floor(v) === v && v <= MAX_SAFE_INT;
}

function parsePositiveInt(raw: Object | undefined | null): number {
  if (typeof raw === 'number') {
    return isPositiveSafeInt(raw) ? raw : 0;
  }
  if (typeof raw === 'string') {
    const s: string = raw.trim();
    if (!/^[1-9]\d*$/.test(s)) {
      return 0;
    }
    const n: number = Number(s);
    return isPositiveSafeInt(n) ? n : 0;
  }
  return 0;
}

function codePointCount(s: string): number {
  let count: number = 0;
  for (let i = 0; i < s.length; i++) {
    const c: number = s.charCodeAt(i);
    if (c >= 0xD800 && c <= 0xDBFF && i + 1 < s.length) {
      const next: number = s.charCodeAt(i + 1);
      if (next >= 0xDC00 && next <= 0xDFFF) {
        i++;
      }
    }
    count++;
  }
  return count;
}

function errorStatusCode(e: BusinessError): number {
  if (e === undefined || e === null) {
    return 0;
  }
  const n: number = Number(e.code);
  return isFinite(n) ? Math.trunc(n) : 0;
}

function isHiddenStatus(code: number): boolean {
  return code === 401 || code === 403 || code === 404;
}

function formatMutationError(code: number, present: boolean): string {
  if (code === 401) {
    return '登录状态已失效，请重新登录';
  }
  if (code === 403) {
    return '当前账号无权修改我的标签';
  }
  if (code === 400 || code === 422) {
    return '标签名称无效或超出 64 字限制';
  }
  if (code === 0 || code === 408) {
    return '连接中断，更改未保存，请重试';
  }
  return present ? '添加标签失败，请重试' : '移除标签失败，请重试';
}

function normalizePersonalTags(rawText: string): PersonalTagsPayload {
  const empty: PersonalTagsPayload = { items: [], common: [] };
  if (rawText.length === 0) {
    return empty;
  }
  let parsed: Record<string, Object> | undefined = undefined;
  try {
    const obj = JSON.parse(rawText) as Record<string, Object>;
    if (obj !== undefined && obj !== null && typeof obj === 'object') {
      parsed = obj;
    }
  } catch (_ignored) {
    return empty;
  }
  if (parsed === undefined) {
    return empty;
  }
  const items: PersonalTagItem[] = [];
  const seenIds: Set<number> = new Set<number>();
  const rawItems: Object | undefined = parsed['items'];
  if (rawItems !== undefined && Array.isArray(rawItems)) {
    const arr: Object[] = rawItems as Object[];
    for (let i = 0; i < arr.length; i++) {
      const entry: Object = arr[i];
      if (entry === undefined || entry === null || typeof entry !== 'object') {
        continue;
      }
      const rec = entry as Record<string, Object>;
      const id: number = parsePositiveInt(rec['id']);
      const rawName: Object | undefined = rec['name'];
      const name: string = typeof rawName === 'string' ? (rawName as string).trim() : '';
      if (id <= 0 || name.length === 0 || seenIds.has(id)) {
        continue;
      }
      seenIds.add(id);
      items.push({ id: id, name: name });
    }
  }
  const common: string[] = [];
  const seenCommon: Set<string> = new Set<string>();
  const rawCommon: Object | undefined = parsed['common'];
  if (rawCommon !== undefined && Array.isArray(rawCommon)) {
    const arr: Object[] = rawCommon as Object[];
    for (let i = 0; i < arr.length; i++) {
      const entry: Object = arr[i];
      if (typeof entry !== 'string') {
        continue;
      }
      const name: string = (entry as string).trim();
      if (name.length === 0 || seenCommon.has(name)) {
        continue;
      }
      seenCommon.add(name);
      common.push(name);
    }
  }
  return { items: items, common: common };
}

function toFacetItems(items: PersonalTagItem[]): FacetItem[] {
  const out: FacetItem[] = [];
  for (let i = 0; i < items.length; i++) {
    const f: FacetItem = emptyFacet();
    f.id = items[i].id;
    f.name = items[i].name;
    out.push(f);
  }
  return out;
}

function isRestrictedRole(role: string): boolean {
  return role === 'guest' || role === 'demo' || role === 'trial';
}

/**
 * 账号私有「我的标签」：与片源标签完全独立。
 *
 * 隐私与健壮性约束：
 * - 标签文字仅通过 POST body 提交，不写日志、不落盘缓存；
 * - 换片/切号/销毁自动失效在途请求，杜绝迟到回写；
 * - 试用/访客/无权限/旧服 404 自动隐藏，断网可原地重试。
 */
@Component
export struct PersonalTags {
  @Watch('onMetaIdChange') @Prop metaId: number = 0;
  @Watch('onSessionSignalChange') @Prop sessionSig: number = 0;
  @Prop standalone: boolean = false;
  @StorageProp('averaUserName') @Watch('onAccountChange') accountName: string = '';
  @StorageProp('averaUserRole') @Watch('onAccountChange') accountRole: string = '';
  onVisibilityChange: (visible: boolean) => void = (_visible: boolean) => {};
  onTagsChanged: (items: FacetItem[]) => void = (_items: FacetItem[]) => {};

  @State loaded: boolean = false;
  @State hidden: boolean = false;
  @State loadError: boolean = false;
  @State items: PersonalTagItem[] = [];
  @State common: string[] = [];
  @State open: boolean = false;
  @State input: string = '';
  @State confirmRemoveId: number = 0;
  @State pending: boolean = false;
  @State submitError: PersonalTagErrorState | undefined = undefined;

  private alive: boolean = false;
  private loadSeq: number = 0;
  private mutSeq: number = 0;
  private boundSession: AccountSession | undefined = undefined;

  aboutToAppear(): void {
    this.alive = true;
    this.loadTags();
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.loadSeq++;
    this.mutSeq++;
  }

  private notifyVisibility(visible: boolean): void {
    this.onVisibilityChange(visible);
  }

  private canAccess(): boolean {
    if (!isPositiveSafeInt(this.metaId)) {
      return false;
    }
    if (!Store.I.ready || Store.I.user.length === 0 || Store.I.token.trim().length === 0) {
      return false;
    }
    if (isRestrictedRole(this.accountRole)) {
      return false;
    }
    if (Store.I.me !== undefined && isRestrictedRole(Store.I.me.role)) {
      return false;
    }
    return true;
  }

  private resetLocalState(): void {
    this.loadSeq++;
    this.mutSeq++;
    this.loaded = false;
    this.hidden = false;
    this.loadError = false;
    this.items = [];
    this.common = [];
    this.open = false;
    this.input = '';
    this.confirmRemoveId = 0;
    this.pending = false;
    this.submitError = undefined;
    this.boundSession = undefined;
    this.notifyVisibility(false);
  }

  private onMetaIdChange(): void {
    this.resetLocalState();
    if (this.alive) {
      this.loadTags();
    }
  }

  private onAccountChange(): void {
    this.resetLocalState();
    if (this.alive) {
      this.loadTags();
    }
  }

  private onSessionSignalChange(): void {
    if (!this.alive) {
      return;
    }
    if (this.boundSession !== undefined && !Store.I.isSessionCurrent(this.boundSession)) {
      this.resetLocalState();
      this.loadTags();
      return;
    }
    if (!this.canAccess() && (this.loaded || this.loadError)) {
      this.resetLocalState();
      return;
    }
    if (this.canAccess() && !this.loaded && !this.hidden && !this.loadError) {
      this.loadTags();
    }
  }

  private async loadTags(): Promise<void> {
    if (!this.alive) {
      return;
    }
    if (!this.canAccess()) {
      this.hidden = true;
      this.loaded = false;
      this.loadError = false;
      this.notifyVisibility(false);
      return;
    }
    const reqMid: number = this.metaId;
    const reqSess: AccountSession = Store.I.captureSession();
    const seq: number = ++this.loadSeq;
    this.boundSession = reqSess;
    this.loadError = false;
    this.hidden = false;
    try {
      const text: string = await httpGet(
        `${Store.I.user}/api/v1/memories/${reqMid}/tags`,
        Store.I.token
      );
      if (!this.alive || seq !== this.loadSeq || this.metaId !== reqMid || !Store.I.isSessionCurrent(reqSess)) {
        return;
      }
      const data: PersonalTagsPayload = normalizePersonalTags(text);
      this.items = data.items;
      this.common = data.common;
      this.loaded = true;
      this.hidden = false;
      this.loadError = false;
      this.confirmRemoveId = 0;
      this.notifyVisibility(true);
      this.onTagsChanged(toFacetItems(data.items));
    } catch (err) {
      if (!this.alive || seq !== this.loadSeq || this.metaId !== reqMid || !Store.I.isSessionCurrent(reqSess)) {
        return;
      }
      const e = err as BusinessError;
      const code: number = errorStatusCode(e);
      if (isHiddenStatus(code)) {
        this.hidden = true;
        this.loaded = false;
        this.loadError = false;
        this.items = [];
        this.common = [];
        this.notifyVisibility(false);
        return;
      }
      this.loaded = false;
      this.loadError = true;
      this.notifyVisibility(true);
    }
  }

  private trimmedInput(): string {
    return this.input.trim();
  }

  private hasTagName(name: string): boolean {
    for (let i = 0; i < this.items.length; i++) {
      if (this.items[i].name === name) {
        return true;
      }
    }
    return false;
  }

  private isInputTooLong(): boolean {
    return codePointCount(this.trimmedInput()) > MAX_PERSONAL_TAG_LEN;
  }

  private isAlreadyBound(): boolean {
    const t: string = this.trimmedInput();
    return t.length > 0 && this.hasTagName(t);
  }

  private canSubmitInput(): boolean {
    const t: string = this.trimmedInput();
    return !this.pending && t.length > 0 && codePointCount(t) <= MAX_PERSONAL_TAG_LEN && !this.hasTagName(t);
  }

  private suggestions(): string[] {
    const out: string[] = [];
    for (let i = 0; i < this.common.length; i++) {
      const name: string = this.common[i];
      if (!this.hasTagName(name)) {
        out.push(name);
      }
    }
    return out;
  }

  private submitInput(): void {
    if (!this.canSubmitInput()) {
      return;
    }
    this.mutateTag(this.trimmedInput(), true, 'input');
  }

  private retrySubmit(): void {
    const err: PersonalTagErrorState | undefined = this.submitError;
    if (err === undefined || this.pending) {
      return;
    }
    this.mutateTag(err.name, err.present, err.source);
  }

  private async mutateTag(rawName: string, present: boolean, source: string): Promise<void> {
    const name: string = rawName.trim();
    if (name.length === 0 || (present && codePointCount(name) > MAX_PERSONAL_TAG_LEN)) {
      return;
    }
    if (this.pending || !this.canAccess()) {
      return;
    }
    const reqMid: number = this.metaId;
    const reqSess: AccountSession = Store.I.captureSession();
    const seq: number = ++this.mutSeq;
    this.pending = true;
    this.submitError = undefined;
    try {
      const body: PersonalTagMutationBody = { name: name, present: present };
      const text: string = await httpPost(
        `${Store.I.user}/api/v1/memories/${reqMid}/tags`,
        Store.I.token,
        JSON.stringify(body)
      );
      if (!Store.I.isSessionCurrent(reqSess)) { return; }
      // A quick Back may have removed this row while the server was saving it.
      dropPageCache();
      Store.I.notePersonalTagChange();
      if (!this.alive || seq !== this.mutSeq || this.metaId !== reqMid) { return; }
      const next: PersonalTagsPayload = normalizePersonalTags(text);
      this.items = next.items;
      this.common = next.common;
      this.loaded = true;
      this.confirmRemoveId = 0;
      this.submitError = undefined;
      if (present && source === 'input' && this.input.trim() === name) {
        this.input = '';
      }
      this.onTagsChanged(toFacetItems(next.items));
    } catch (err) {
      if (!this.alive || seq !== this.mutSeq || this.metaId !== reqMid || !Store.I.isSessionCurrent(reqSess)) {
        return;
      }
      const e = err as BusinessError;
      const code: number = errorStatusCode(e);
      if (code === 404) {
        this.hidden = true;
        this.loaded = false;
        this.open = false;
        this.notifyVisibility(false);
        return;
      }
      this.submitError = {
        name: name,
        present: present,
        source: source,
        message: formatMutationError(code, present)
      };
    } finally {
      if (seq === this.mutSeq && this.alive) {
        this.pending = false;
      }
    }
  }

  private openTagFacet(tag: PersonalTagItem): void {
    if (!isPositiveSafeInt(tag.id)) {
      return;
    }
    const params: FacetParams = { kind: 'user_tag', id: tag.id, name: tag.name };
    router.pushUrl({ url: 'ext/facets/FacetPage', params: params });
  }

  build() {
    if (this.hidden || (!this.loaded && !this.loadError)) {
      Column()
        .width(0)
        .height(0)
    } else if (this.loadError) {
      Row({ space: 8 }) {
        Text('我的标签加载失败')
          .fontSize(11)
          .fontColor(Theme.TEXT_DIM)
        Text('重试')
          .fontSize(11)
          .fontColor(Theme.ACCENT_INK)
          .padding({ left: 9, right: 9, top: 4, bottom: 4 })
          .backgroundColor(Theme.CARD_HI)
          .border({ width: 0.75, color: Theme.STROKE })
          .borderRadius(Theme.R_PILL)
          .onClick(() => {
            this.loadTags();
          })
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)
      .margin({ top: this.standalone ? 14 : 0 })
    } else {
      Column({ space: 8 }) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          Text(this.open ? '收起我的标签' : '我的标签 ＋')
            .fontSize(11)
            .fontWeight(this.open ? FontWeight.Medium : FontWeight.Normal)
            .fontColor(this.open ? Theme.ACCENT_INK : Theme.TEXT_DIM)
            .padding({ left: 10, right: 10, top: 4, bottom: 4 })
            .backgroundColor(this.open ? Theme.accentAlpha(0.16) : Theme.CARD_HI)
            .border({ width: 0.75, color: this.open ? Theme.inkAlpha(0.45) : Theme.STROKE })
            .borderRadius(Theme.R_PILL)
            .margin({ right: 6, bottom: 6 })
            .onClick(() => {
              this.confirmRemoveId = 0;
              this.submitError = undefined;
              this.open = !this.open;
            })

          if (!this.open) {
            ForEach(this.items, (tag: PersonalTagItem) => {
              Text(tag.name)
                .fontSize(11)
                .fontColor(Theme.ACCENT_INK)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .constraintSize({ maxWidth: 200 })
                .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                .backgroundColor(Theme.ACCENT_SOFT)
                .border({ width: 0.75, color: Theme.inkAlpha(0.36) })
                .borderRadius(Theme.R_PILL)
                .margin({ right: 6, bottom: 6 })
                .onClick(() => {
                  this.openTagFacet(tag);
                })
            }, (tag: PersonalTagItem) => `pt-${tag.id}`)
          }
        }
        .width('100%')

        if (this.open) {
          Column({ space: 8 }) {
            if (this.items.length > 0) {
              Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                ForEach(this.items, (tag: PersonalTagItem) => {
                  if (this.confirmRemoveId === tag.id) {
                    Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                      Text(tag.name)
                        .fontSize(11)
                        .fontColor(Theme.TEXT)
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                        .constraintSize({ maxWidth: 120 })
                        .margin({ right: 6 })
                      Text('确认移除')
                        .fontSize(10.5)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.DANGER)
                        .opacity(this.pending ? 0.5 : 1)
                        .margin({ right: 6 })
                        .onClick(() => {
                          if (!this.pending) {
                            this.mutateTag(tag.name, false, 'remove');
                          }
                        })
                      Text('取消')
                        .fontSize(10.5)
                        .fontColor(Theme.TEXT_DIM)
                        .opacity(this.pending ? 0.5 : 1)
                        .onClick(() => {
                          if (!this.pending) {
                            this.confirmRemoveId = 0;
                          }
                        })
                    }
                    .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                    .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.12))
                    .border({ width: 0.75, color: Theme.DANGER })
                    .borderRadius(Theme.R_PILL)
                    .margin({ right: 6, bottom: 6 })
                  } else {
                    Row({ space: 5 }) {
                      Text(tag.name)
                        .fontSize(11)
                        .fontColor(Theme.ACCENT_INK)
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                        .constraintSize({ maxWidth: 168 })
                        .onClick(() => {
                          this.openTagFacet(tag);
                        })
                      Text('✕')
                        .fontSize(10)
                        .fontColor(Theme.TEXT_DIM)
                        .padding({ left: 3, right: 2 })
                        .opacity(this.pending ? 0.5 : 1)
                        .onClick(() => {
                          if (!this.pending) {
                            this.submitError = undefined;
                            this.confirmRemoveId = tag.id;
                          }
                        })
                    }
                    .alignItems(VerticalAlign.Center)
                    .padding({ left: 9, right: 7, top: 4, bottom: 4 })
                    .backgroundColor(Theme.ACCENT_SOFT)
                    .border({ width: 0.75, color: Theme.inkAlpha(0.36) })
                    .borderRadius(Theme.R_PILL)
                    .margin({ right: 6, bottom: 6 })
                  }
                }, (tag: PersonalTagItem) => `pt-edit-${tag.id}`)
              }
              .width('100%')
            }

            Row({ space: 8 }) {
              TextInput({ text: this.input, placeholder: '输入我的标签（最多 64 字）' })
                .layoutWeight(1)
                .height(34)
                .maxLength(MAX_PERSONAL_TAG_LEN)
                .fontSize(12)
                .fontColor(Theme.TEXT)
                .placeholderColor(Theme.TEXT_FAINT)
                .backgroundColor(Theme.BG_RAISED)
                .border({ width: 0.75, color: Theme.STROKE })
                .borderRadius(8)
                .padding({ left: 10, right: 10 })
                .enabled(!this.pending)
                .enterKeyType(EnterKeyType.Done)
                .onChange((v: string) => {
                  this.input = v;
                  if (this.submitError !== undefined && this.submitError.source === 'input') {
                    this.submitError = undefined;
                  }
                })
                .onSubmit(() => {
                  this.submitInput();
                })

              Text(this.pending ? '处理中' : '添加')
                .fontSize(11.5)
                .fontWeight(FontWeight.Medium)
                .fontColor(this.canSubmitInput() ? Theme.ACCENT_INK : Theme.TEXT_FAINT)
                .padding({ left: 12, right: 12, top: 7, bottom: 7 })
                .backgroundColor(this.canSubmitInput() ? Theme.accentAlpha(0.16) : Theme.CARD_HI)
                .border({ width: 0.75, color: this.canSubmitInput() ? Theme.inkAlpha(0.42) : Theme.STROKE })
                .borderRadius(Theme.R_PILL)
                .opacity(this.canSubmitInput() ? 1 : 0.6)
                .onClick(() => {
                  this.submitInput();
                })
            }
            .width('100%')
            .alignItems(VerticalAlign.Center)

            if (this.isInputTooLong()) {
              Text('标签最多 64 个字')
                .fontSize(10.5)
                .fontColor(Theme.DANGER)
                .width('100%')
            } else if (this.isAlreadyBound()) {
              Text(`这部作品已有「${this.trimmedInput()}」`)
                .fontSize(10.5)
                .fontColor(Theme.TEXT_DIM)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .width('100%')
            }

            if (this.suggestions().length > 0) {
              Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                Text('常用')
                  .fontSize(10.5)
                  .fontColor(Theme.TEXT_FAINT)
                  .margin({ right: 6, bottom: 6 })
                ForEach(this.suggestions(), (name: string) => {
                  Text(`＋ ${name}`)
                    .fontSize(11)
                    .fontColor(Theme.TEXT_DIM)
                    .maxLines(1)
                    .textOverflow({ overflow: TextOverflow.Ellipsis })
                    .constraintSize({ maxWidth: 160 })
                    .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                    .backgroundColor(Theme.CARD_HI)
                    .border({ width: 0.75, color: Theme.STROKE })
                    .borderRadius(Theme.R_PILL)
                    .margin({ right: 6, bottom: 6 })
                    .opacity(this.pending ? 0.5 : 1)
                    .onClick(() => {
                      this.mutateTag(name, true, 'recent');
                    })
                }, (name: string) => `pt-sug-${name}`)
              }
              .width('100%')
            }

            if (this.submitError !== undefined) {
              Row({ space: 8 }) {
                Text(this.submitError.message)
                  .fontSize(11)
                  .fontColor(Theme.DANGER)
                  .layoutWeight(1)
                Text('重试')
                  .fontSize(11)
                  .fontColor(Theme.ACCENT_INK)
                  .padding({ left: 8, right: 8, top: 3, bottom: 3 })
                  .backgroundColor(Theme.ACCENT_SOFT)
                  .border({ width: 0.75, color: Theme.inkAlpha(0.36) })
                  .borderRadius(Theme.R_PILL)
                  .opacity(this.pending ? 0.5 : 1)
                  .onClick(() => {
                    this.retrySubmit();
                  })
                Text('✕')
                  .fontSize(11)
                  .fontColor(Theme.TEXT_DIM)
                  .padding({ left: 4, right: 2, top: 2, bottom: 2 })
                  .onClick(() => {
                    this.submitError = undefined;
                  })
              }
              .width('100%')
              .alignItems(VerticalAlign.Center)
              .padding({ left: 10, right: 8, top: 7, bottom: 7 })
              .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.10))
              .border({ width: 0.75, color: Theme.DANGER })
              .borderRadius(8)
            }
          }
          .width('100%')
          .alignItems(HorizontalAlign.Start)
          .padding(10)
          .backgroundColor(Theme.CARD)
          .border({ width: 0.75, color: Theme.STROKE })
          .borderRadius(Theme.RADIUS)
        }
      }
      .width('100%')
      .alignItems(HorizontalAlign.Start)
      .margin({ top: this.standalone ? 14 : 0 })
    }
  }
}
