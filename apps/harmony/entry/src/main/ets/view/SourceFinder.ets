import { pasteboard } from '@kit.BasicServicesKit';
import { promptAction } from '@kit.ArkUI';
import { httpGet, httpPost } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';

const RETRY_SOURCES: string[] = ['javdb', 'javbus', 'sukebei'];
const INVALID_CODE_RE: RegExp = /[/?#]/;
const UNSAFE_TEXT_RE: RegExp =
  /(:\/\/|magnet:|ed2k:|www\.|[a-zA-Z]:\\|\\\\|\/(?:mnt|volume\d*|data|media|srv|home|users|var|tmp)\/|提取码|访问码|密码|口令|\b(?:pwd|pass|passwd|password|secret|token)\s*[:=])/i;

interface SniffLinkRaw {
  uri?: string;
  title?: string;
  label?: string;
  size_text?: string;
}

interface SniffGetResp {
  items?: SniffLinkRaw[];
}

interface SniffActiveResp {
  items?: SniffLinkRaw[];
  failed_sources?: string[];
  skipped_unreleased?: boolean;
}

interface FileCandidateRaw {
  id?: number;
  version?: string;
  owner_id?: number;
  number?: string;
  title?: string;
  file?: string;
  library?: string;
  size?: number;
  duration?: number;
  is_strm?: boolean;
  assigned?: boolean;
}

interface FilesResp {
  target?: string;
  items?: FileCandidateRaw[];
  more?: boolean;
  assigned?: FileCandidateRaw[];
}

interface AssignReq {
  target: string;
  source_id: number;
  version: string;
  undo: boolean;
}

interface AssignResp {
  ok?: boolean;
  item_id?: number;
  old_item_id?: number;
}

class LinkRow {
  uri: string;
  title: string;
  label: string;
  sizeText: string;

  constructor(uri: string, title: string, label: string, sizeText: string) {
    this.uri = uri;
    this.title = title;
    this.label = label;
    this.sizeText = sizeText;
  }
}

class FileRow {
  id: number;
  version: string;
  ownerId: number;
  number: string;
  title: string;
  file: string;
  library: string;
  size: number;
  duration: number;
  isStrm: boolean;
  assigned: boolean;

  constructor(
    id: number,
    version: string,
    ownerId: number,
    number: string,
    title: string,
    file: string,
    library: string,
    size: number,
    duration: number,
    isStrm: boolean,
    assigned: boolean
  ) {
    this.id = id;
    this.version = version;
    this.ownerId = ownerId;
    this.number = number;
    this.title = title;
    this.file = file;
    this.library = library;
    this.size = size;
    this.duration = duration;
    this.isStrm = isStrm;
    this.assigned = assigned;
  }
}

function asStr(v: string | undefined): string {
  return typeof v === 'string' ? v : '';
}

function asInt(v: number | undefined): number {
  const n: number = Math.trunc(Number(v) || 0);
  return Number.isFinite(n) ? n : 0;
}

function isUnsafeText(s: string): boolean {
  if (UNSAFE_TEXT_RE.test(s)) {
    return true;
  }
  return s.startsWith('/') && s.indexOf('/', 1) > 0;
}

function safeResourceName(title: string, label: string, index: number): string {
  const t: string = title.trim();
  if (t.length > 0 && !isUnsafeText(t)) {
    return t;
  }
  const l: string = label.trim();
  if (l.length > 0 && !isUnsafeText(l)) {
    return l;
  }
  return `资源 ${index + 1}`;
}

function safeSizeText(raw: string): string {
  const s: string = raw.trim();
  return s.length > 0 && !isUnsafeText(s) ? s : '';
}

function displayFileName(raw: string): string {
  const s: string = raw.trim();
  if (s.length === 0) {
    return '未命名文件';
  }
  const parts: string[] = s.split(/[/\\]+/);
  for (let i = parts.length - 1; i >= 0; i--) {
    if (parts[i].length > 0) {
      return parts[i];
    }
  }
  return s;
}

function formatBytes(bytes: number): string {
  const mb: number = 1048576;
  const gb: number = 1073741824;
  if (bytes >= gb) {
    return `${(bytes / gb).toFixed(2)} GB`;
  }
  return `${(bytes / mb).toFixed(1)} MB`;
}

function ownerLabel(f: FileRow): string {
  const parts: string[] = [];
  if (f.number.length > 0) {
    parts.push(f.number);
  }
  if (f.title.length > 0) {
    parts.push(f.title);
  }
  return parts.length > 0 ? parts.join(' ') : `条目 #${f.ownerId}`;
}

function fileMeta(f: FileRow): string {
  const parts: string[] = [];
  if (f.library.length > 0) {
    parts.push(f.library);
  }
  if (f.isStrm) {
    parts.push('STRM');
  }
  if (f.duration > 0) {
    parts.push(f.duration < 60 ? `${f.duration} 秒` : `${Math.round(f.duration / 60)} 分钟`);
  }
  if (f.size > 0) {
    parts.push(formatBytes(f.size));
  }
  return parts.join(' · ');
}

function parseLinks(rawList: SniffLinkRaw[] | undefined): LinkRow[] {
  if (!Array.isArray(rawList)) {
    return [];
  }
  const seen: Set<string> = new Set<string>();
  const out: LinkRow[] = [];
  for (let i = 0; i < rawList.length; i++) {
    const r: SniffLinkRaw = rawList[i];
    if (r === undefined || r === null) {
      continue;
    }
    const uri: string = asStr(r.uri).trim();
    const low: string = uri.toLowerCase();
    if (!(low.startsWith('magnet:?') || low.startsWith('ed2k://|file|')) || /[\x00-\x1f\x7f]/.test(uri)) {
      continue;
    }
    if (seen.has(uri)) {
      continue;
    }
    seen.add(uri);
    out.push(new LinkRow(uri, asStr(r.title).trim(), asStr(r.label).trim(), asStr(r.size_text).trim()));
  }
  return out;
}

function parseFailedSources(rawList: string[] | undefined): string[] {
  if (!Array.isArray(rawList)) {
    return [];
  }
  const out: string[] = [];
  for (let i = 0; i < rawList.length; i++) {
    const s: string = asStr(rawList[i]).trim().toLowerCase();
    if (RETRY_SOURCES.indexOf(s) >= 0 && out.indexOf(s) < 0) {
      out.push(s);
    }
  }
  return out;
}

function parseFiles(rawList: FileCandidateRaw[] | undefined): FileRow[] {
  if (!Array.isArray(rawList)) {
    return [];
  }
  const out: FileRow[] = [];
  for (let i = 0; i < rawList.length; i++) {
    const r: FileCandidateRaw = rawList[i];
    if (r === undefined || r === null) {
      continue;
    }
    const id: number = asInt(r.id);
    if (id <= 0 || asInt(r.owner_id) <= 0 || asStr(r.version).length === 0) {
      continue;
    }
    out.push(
      new FileRow(
        id,
        asStr(r.version),
        asInt(r.owner_id),
        asStr(r.number).trim(),
        asStr(r.title).trim(),
        asStr(r.file).trim(),
        asStr(r.library).trim(),
        Math.max(0, asInt(r.size)),
        Math.max(0, asInt(r.duration)),
        Boolean(r.is_strm),
        Boolean(r.assigned)
      )
    );
  }
  return out;
}

@Component
export struct SourceFinderSheet {
  itemId: number = 0;
  code: string = '';
  title: string = '';
  canSniff: boolean = false;
  onChanged: () => void = () => {};
  onRepair: () => void = () => {};
  onClose: () => void = () => {};

  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @State noticeMsg: string = '';

  // Sniff state
  @State links: LinkRow[] = [];
  @State failedSources: string[] = [];
  @State loadingLinks: boolean = false;
  @State sniffing: boolean = false;
  @State sniffDone: boolean = false;
  @State skippedUnreleased: boolean = false;
  @State sniffError: string = '';

  // Admin file-match state
  @State isAdminUser: boolean = false;
  @State filesOpen: boolean = false;
  @State filesLoading: boolean = false;
  @State filesMore: boolean = false;
  @State queryInput: string = '';
  @State activeQuery: string = '';
  @State queryHint: string = '';
  @State fileItems: FileRow[] = [];
  @State assignedFiles: FileRow[] = [];
  @State filesError: string = '';
  @State pairBusy: boolean = false;
  @State pairError: string = '';
  @State hasPrevPage: boolean = false;

  private alive: boolean = false;
  private boundSession: AccountSession | null = null;
  private boundTargetKey: string = '';
  private sniffSeq: number = 0;
  private fileSeq: number = 0;
  private pairSeq: number = 0;
  private filesTarget: string = '';
  private offsetHistory: number[] = [0];
  private lastPageCount: number = 0;
  private confirmOpen: boolean = false;
   @StorageProp('averaUserName') @Watch('sessionUpdated') sessionName: string = '';
   @StorageProp('averaIsAdmin') @Watch('sessionUpdated') sessionAdmin: boolean = false;

   private sessionUpdated(): void {
     if (this.alive && (!this.isSessionAlive(this.boundSession) || this.isAdminUser !== Store.I.isAdmin())) {
       this.alive = false;
       this.links = [];
       this.assignedFiles = [];
       this.fileItems = [];
       this.onClose();
     }
   }
  aboutToAppear(): void {
    this.alive = true;
    if (!this.isAuthed()) {
      this.onClose();
      return;
    }
    this.boundSession = Store.I.captureSession();
    this.boundTargetKey = this.targetKey();
    this.isAdminUser = Store.I.isAdmin();
    this.queryInput = this.code.trim();
    if (this.itemId <= 0) {
      return;
    }
    if (this.effectiveCanSniff()) {
      this.loadCachedLinks();
    }
    if (this.isAdminUser) {
      this.loadAssignedSummary();
    }
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.sniffSeq += 1;
    this.fileSeq += 1;
    this.pairSeq += 1;
    this.boundSession = null;
    this.boundTargetKey = '';
    this.confirmOpen = false;
  }

  private isAuthed(): boolean {
    return Store.I.token.trim().length > 0 && Store.I.user.trim().length > 0;
  }

  private targetKey(): string {
    return `${this.itemId}|${this.code.trim()}`;
  }

  private isSessionAlive(bound: AccountSession | null, targetKey?: string): boolean {
    if (!this.alive || bound === null || !this.isAuthed()) {
      return false;
    }
    if (!Store.I.isSessionCurrent(bound)) {
      return false;
    }
    const key: string = targetKey !== undefined ? targetKey : this.boundTargetKey;
    return key.length > 0 && key === this.targetKey();
  }

  private effectiveCanSniff(): boolean {
    const c: string = this.code.trim();
    return this.canSniff && c.length > 0 && !c.startsWith('NONSTD-') && !INVALID_CODE_RE.test(c);
  }

  private async copyText(value: string, label: string): Promise<void> {
    const text: string = value.trim();
    const bound: AccountSession | null = this.boundSession;
    const key: string = this.boundTargetKey;
    if (text.length === 0 || !this.isSessionAlive(bound, key)) {
      return;
    }
    try {
      const data: pasteboard.PasteData = pasteboard.createData(pasteboard.MIMETYPE_TEXT_PLAIN, text);
      const board: pasteboard.SystemPasteboard = pasteboard.getSystemPasteboard();
      await board.setData(data);
      if (!this.isSessionAlive(bound, key)) {
        return;
      }
      this.noticeMsg = `已复制${label}`;
    } catch (_) {
      if (this.isSessionAlive(bound, key)) {
        this.noticeMsg = '复制失败，请重试';
      }
    }
  }

  private async loadCachedLinks(): Promise<void> {
    const bound: AccountSession | null = this.boundSession;
    const key: string = this.boundTargetKey;
    const c: string = this.code.trim();
    if (!this.effectiveCanSniff() || !this.isSessionAlive(bound, key)) {
      return;
    }
    const seq: number = ++this.sniffSeq;
    this.loadingLinks = true;
    try {
      const url: string = `${Store.I.user}/api/v1/ingest/sniff/${encodeURIComponent(c)}`;
      const text: string = await httpGet(url, Store.I.token);
      if (!this.isSessionAlive(bound, key) || seq !== this.sniffSeq) {
        return;
      }
      const parsed: SniffGetResp = JSON.parse(text) as SniffGetResp;
      this.links = parseLinks(parsed !== undefined && parsed !== null ? parsed.items : undefined);
      this.loadingLinks = false;
    } catch (_) {
      if (this.isSessionAlive(bound, key) && seq === this.sniffSeq) {
        this.loadingLinks = false;
      }
    }
  }

  private async runSniff(source: string): Promise<void> {
    if (this.sniffing || !this.effectiveCanSniff()) {
      return;
    }
    if (source.length > 0 && RETRY_SOURCES.indexOf(source) < 0) {
      return;
    }
    const bound: AccountSession | null = this.boundSession;
    const key: string = this.boundTargetKey;
    const c: string = this.code.trim();
    if (!this.isSessionAlive(bound, key) || c.length === 0) {
      return;
    }
    const seq: number = ++this.sniffSeq;
    this.loadingLinks = false;
    this.sniffing = true;
    this.sniffError = '';
    this.noticeMsg = '';
    try {
      const encoded: string = encodeURIComponent(c);
      const query: string = source.length > 0 ? `?source=${encodeURIComponent(source)}` : '';
      const activeUrl: string = `${Store.I.user}/api/v1/ingest/sniff/${encoded}/active${query}`;
      const text: string = await httpPost(activeUrl, Store.I.token, '{}', 30000);
      if (!this.isSessionAlive(bound, key) || seq !== this.sniffSeq) {
        return;
      }
      const parsed: SniffActiveResp = JSON.parse(text) as SniffActiveResp;
      const incomingFailed: string[] = parseFailedSources(
        parsed !== undefined && parsed !== null ? parsed.failed_sources : undefined
      );
      const nextFailed: string[] = [];
      if (source.length > 0) {
        for (let i = 0; i < this.failedSources.length; i++) {
          const oldSrc: string = this.failedSources[i];
          if (oldSrc !== source && nextFailed.indexOf(oldSrc) < 0) {
            nextFailed.push(oldSrc);
          }
        }
      }
      for (let i = 0; i < incomingFailed.length; i++) {
        if (nextFailed.indexOf(incomingFailed[i]) < 0) {
          nextFailed.push(incomingFailed[i]);
        }
      }
      const skipped: boolean = parsed !== undefined && parsed !== null && Boolean(parsed.skipped_unreleased);
      let items: LinkRow[] =
        parsed !== undefined && parsed !== null && Array.isArray(parsed.items)
          ? parseLinks(parsed.items)
          : this.links;
      try {
        const getText: string = await httpGet(`${Store.I.user}/api/v1/ingest/sniff/${encoded}`, Store.I.token);
        if (!this.isSessionAlive(bound, key) || seq !== this.sniffSeq) {
          return;
        }
        const refreshed: SniffGetResp = JSON.parse(getText) as SniffGetResp;
        items = parseLinks(refreshed !== undefined && refreshed !== null ? refreshed.items : undefined);
      } catch (_) {}
      if (!this.isSessionAlive(bound, key) || seq !== this.sniffSeq) { return; }
      this.links = items;
      this.failedSources = nextFailed;
      this.skippedUnreleased = skipped;
      this.sniffDone = true;
      this.sniffing = false;
      this.sniffError = '';
    } catch (_) {
      if (!this.isSessionAlive(bound, key) || seq !== this.sniffSeq) {
        return;
      }
      this.sniffing = false;
      this.sniffDone = true;
      this.sniffError = '部分链接未能查完，可以再试或先复制番号。';
    }
  }

  private async loadAssignedSummary(): Promise<void> {
    const bound: AccountSession | null = this.boundSession;
    const key: string = this.boundTargetKey;
    if (!Store.I.isAdmin() || this.itemId <= 0 || !this.isSessionAlive(bound, key)) {
      return;
    }
    const seq: number = ++this.fileSeq;
    try {
      const url: string = `${Store.I.user}/api/v1/catalog/items/${this.itemId}/files?q=&offset=0`;
      const text: string = await httpGet(url, Store.I.token);
      if (!this.isSessionAlive(bound, key) || seq !== this.fileSeq || !Store.I.isAdmin()) {
        return;
      }
      const parsed: FilesResp = JSON.parse(text) as FilesResp;
      if (parsed === undefined || parsed === null) {
        return;
      }
      this.filesTarget = asStr(parsed.target);
      this.assignedFiles = parseFiles(parsed.assigned).filter((v: FileRow) => v.assigned && v.ownerId === this.itemId);
          } catch (_) {
            if (this.isSessionAlive(bound, key) && seq === this.fileSeq) {
              this.pairError = '无法核实已指定文件，请重试。';
            }
          }
  }

  private async searchFiles(reset: boolean, offsetOverride: number): Promise<void> {
    const bound: AccountSession | null = this.boundSession;
    const key: string = this.boundTargetKey;
    if (!Store.I.isAdmin() || this.itemId <= 0 || !this.isSessionAlive(bound, key)) {
      return;
    }
    if (this.pairBusy) { return; }
    const q: string = reset ? this.queryInput.trim() : this.activeQuery;
    if (q.length === 0) {
      this.queryHint = '请输入文件名、片名或番号再查找';
      this.filesError = '';
      return;
    }
    const nextOffset: number = reset ? 0 : offsetOverride;
    const seq: number = ++this.fileSeq;
    this.activeQuery = q;
    if (reset) {
      this.offsetHistory = [0];
      this.hasPrevPage = false;
      this.lastPageCount = 0;
      this.pairError = '';
    }
    this.queryHint = '';
    this.filesLoading = true;
    this.filesError = '';
    try {
      const url: string =
        `${Store.I.user}/api/v1/catalog/items/${this.itemId}/files?q=${encodeURIComponent(q)}&offset=${nextOffset}`;
      const text: string = await httpGet(url, Store.I.token);
      if (!this.isSessionAlive(bound, key) || seq !== this.fileSeq || !Store.I.isAdmin()) {
        return;
      }
      const parsed: FilesResp = JSON.parse(text) as FilesResp;
      const items: FileRow[] = parseFiles(parsed !== undefined && parsed !== null ? parsed.items : undefined);
      this.filesTarget = parsed !== undefined && parsed !== null ? asStr(parsed.target) : '';
      this.fileItems = items;
      this.assignedFiles = parseFiles(parsed !== undefined && parsed !== null ? parsed.assigned : undefined)
        .filter((v: FileRow) => v.assigned && v.ownerId === this.itemId);
      this.filesMore = parsed !== undefined && parsed !== null && Boolean(parsed.more);
      this.lastPageCount = items.length;
      this.filesLoading = false;
      this.filesError = '';
    } catch (_) {
      if (!this.isSessionAlive(bound, key) || seq !== this.fileSeq) {
        return;
      }
      this.filesLoading = false;
      this.filesError = '暂时无法查找，请核对片库或网络后重试。';
    }
  }

  private toggleFilesPanel(): void {
    if (this.pairBusy) {
      return;
    }
    if (this.filesOpen) {
      this.filesOpen = false;
      this.pairError = '';
      this.queryHint = '';
      return;
    }
    this.filesOpen = true;
    this.pairError = '';
    if (this.queryInput.trim().length > 0) {
      this.searchFiles(true, 0);
    } else {
      this.queryHint = '请输入文件名、片名或番号再查找';
    }
  }

  private goNextPage(): void {
    if (this.filesLoading || !this.filesMore || this.lastPageCount <= 0) {
      return;
    }
    const nextOffset: number = this.offsetHistory[this.offsetHistory.length - 1] + this.lastPageCount;
    this.offsetHistory.push(nextOffset);
    this.hasPrevPage = this.offsetHistory.length > 1;
    this.searchFiles(false, nextOffset);
  }

  private goPrevPage(): void {
    if (this.filesLoading || this.offsetHistory.length <= 1) {
      return;
    }
    this.offsetHistory.pop();
    this.hasPrevPage = this.offsetHistory.length > 1;
    this.searchFiles(false, this.offsetHistory[this.offsetHistory.length - 1]);
  }

  private validCandidate(file: FileRow, undo: boolean): boolean {
    const list: FileRow[] = undo ? this.assignedFiles : this.fileItems;
    return file.assigned === undo && list.some((v: FileRow) => v.id === file.id &&
      v.version === file.version && v.assigned === undo);
  }

  private async confirmAndAssign(file: FileRow, isUndo: boolean): Promise<void> {
    if (this.pairBusy || this.confirmOpen || this.filesLoading || this.pairError.length > 0) {
      return;
    }
    const bound: AccountSession | null = this.boundSession;
    const key: string = this.boundTargetKey;
    if (!Store.I.isAdmin() || this.itemId <= 0 || !this.isSessionAlive(bound, key)) {
      return;
    }
    if (!this.validCandidate(file, isUndo)) {
      this.pairError = '文件状态已变化，请刷新核实。';
      return;
    }
    const reqTarget: string = this.filesTarget;
    if (reqTarget.length === 0 || file.version.length === 0) {
      this.pairError = '文件状态已过期，请刷新核实后再试。';
      return;
    }
    const fromText: string = ownerLabel(file);
    const toParts: string[] = [];
    if (this.code.trim().length > 0) {
      toParts.push(this.code.trim());
    }
    if (this.title.trim().length > 0) {
      toParts.push(this.title.trim());
    }
    const toText: string = toParts.length > 0 ? toParts.join(' ') : '当前作品';
    const meta: string = fileMeta(file);
    const lines: string[] = [displayFileName(file.file)];
    if (meta.length > 0) {
      lines.push(meta);
    }
    lines.push(isUndo ? `撤销这次指定，把文件从「${fromText}」还给原条目？` : `从「${fromText}」改到「${toText}」`);
    lines.push('仅更改这一个文件的归属，不移动原文件。原件、其他版本与两边记录均保留。');

    this.confirmOpen = true;
    let confirmed: boolean = false;
    try {
      const cancelBtn: promptAction.Button = { text: '取消', color: Theme.TEXT_DIM };
      const okBtn: promptAction.Button = {
        text: isUndo ? '确认撤销' : '确认指定',
        color: Theme.ACCENT,
      };
      const dialogOpts: promptAction.ShowDialogOptions = {
        title: isUndo ? '确认撤销指定' : '确认指定文件归属',
        message: lines.join('\n'),
        buttons: [cancelBtn, okBtn],
      };
      const dialogRes: promptAction.ShowDialogSuccessResponse = await this.getUIContext()
        .getPromptAction()
        .showDialog(dialogOpts);
      confirmed = dialogRes.index === 1;
    } catch (_) {
      confirmed = false;
    } finally {
      this.confirmOpen = false;
    }
    if (!confirmed || !this.isSessionAlive(bound, key) || !Store.I.isAdmin() || this.pairBusy) {
      return;
    }
    if (this.filesLoading || this.filesTarget !== reqTarget || !this.validCandidate(file, isUndo)) {
      this.pairError = '文件状态已变化，请刷新核实。';
      return;
    }
    const seq: number = ++this.pairSeq;
    this.fileSeq += 1;
    this.pairBusy = true;
    this.pairError = '';
    this.noticeMsg = '';
    try {
      const body: AssignReq = {
        target: reqTarget,
        source_id: file.id,
        version: file.version,
        undo: isUndo,
      };
      const url: string = `${Store.I.user}/api/v1/catalog/items/${this.itemId}/files`;
      const text: string = await httpPost(url, Store.I.token, JSON.stringify(body));
      if (!this.isSessionAlive(bound, key) || seq !== this.pairSeq) {
        return;
      }
      const parsed: AssignResp = JSON.parse(text) as AssignResp;
      if (parsed === undefined || parsed === null || parsed.ok !== true) {
        this.pairBusy = false;
        this.pairError = '未能更新归属，请刷新核实当前状态后再试。';
        return;
      }
      this.pairBusy = false;
      this.pairError = '';
      this.noticeMsg = isUndo ? '已恢复原归属' : '已指定文件归属';
      this.filesTarget = '';
      this.fileItems = [];
      this.assignedFiles = [];
      this.onChanged();
      if (this.filesOpen && this.activeQuery.length > 0) {
        this.searchFiles(true, 0);
      } else {
        this.loadAssignedSummary();
      }
    } catch (_) {
      if (!this.isSessionAlive(bound, key) || seq !== this.pairSeq) {
        return;
      }
      this.pairBusy = false;
      this.pairError = '暂时无法确认归属，请先刷新核实。';
    }
  }

  private refreshAfterPairError(): void {
    if (this.pairBusy) {
      return;
    }
    this.pairError = '';
    if (this.filesOpen && this.activeQuery.length > 0) {
      this.searchFiles(true, 0);
    } else {
      this.loadAssignedSummary();
    }
  }

  @Builder
  capsuleBtn(label: string, primary: boolean, active: boolean, disabled: boolean, onTap: () => void) {
    Text(label)
      .fontSize(12)
      .fontWeight(FontWeight.Medium)
      .fontColor(disabled ? Theme.TEXT_FAINT : (primary ? Theme.ON_ACCENT : (active ? Theme.ACCENT_INK : Theme.TEXT)))
      .maxLines(1)
      .textOverflow({ overflow: TextOverflow.Ellipsis })
      .padding({ left: 12, right: 12, top: 7, bottom: 7 })
      .backgroundColor(primary ? Theme.ACCENT : (active ? Theme.ACCENT_SOFT : Theme.CARD))
      .borderRadius(Theme.R_PILL)
      .border({ width: 1, color: primary || active ? Theme.ACCENT : Theme.STROKE_HI })
      .margin({ right: 8, bottom: 8 })
      .onClick(() => {
        if (!disabled) {
          onTap();
        }
      })
  }

  build() {
    Column() {
      Row({ space: 8 }) {
        Text('查找片源')
          .fontSize(Theme.T_TITLE)
          .fontWeight(FontWeight.Bold)
          .fontColor(this.themeEpoch >= 0 ? Theme.TEXT : Theme.TEXT)
          .maxLines(1)
          .layoutWeight(1)
        Text('关闭')
          .fontSize(13)
          .fontColor(Theme.TEXT_DIM)
          .padding({ left: 10, right: 6, top: 6, bottom: 6 })
          .onClick(() => { if (!this.pairBusy) { this.onClose(); } })
      }
      .width('100%')
      .padding({ left: Theme.PAGE_PAD, right: 10, top: 10, bottom: 10 })

      Divider().color(Theme.STROKE).strokeWidth(1)

      if (this.noticeMsg.length > 0) {
        Row({ space: 8 }) {
          Text(this.noticeMsg)
            .fontSize(12)
            .fontColor(Theme.ACCENT_INK)
            .layoutWeight(1)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
          Text('知道了')
            .fontSize(12)
            .fontColor(Theme.ACCENT)
            .onClick(() => { this.noticeMsg = ''; })
        }
        .width('100%')
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: 7, bottom: 7 })
        .backgroundColor(Theme.ACCENT_SOFT)
      }

      Scroll() {
        Column({ space: Theme.G_M }) {
          if (this.itemId <= 0) {
            Text('当前作品信息不可用。')
              .fontSize(13)
              .fontColor(Theme.TEXT_DIM)
              .width('100%')
              .padding({ top: 20, bottom: 20 })
          } else {
            // Work summary + code copy
            Column({ space: 6 }) {
              if (this.title.trim().length > 0) {
                Text(this.title.trim())
                  .fontSize(Theme.T_BODY)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                  .maxLines(2)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
                  .width('100%')
              }
              if (this.code.trim().length > 0) {
                Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                  Text(this.code.trim())
                    .fontSize(12)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ACCENT_INK)
                    .margin({ right: 8, bottom: 4 })
                  this.capsuleBtn('复制番号', false, false, false, () => {
                    this.copyText(this.code.trim(), '番号');
                  })
                }
                .width('100%')
              } else if (this.title.trim().length > 0) {
                this.capsuleBtn('复制片名', false, false, false, () => { this.copyText(this.title, '片名'); })
              }
            }
            .width('100%')
            .padding(12)
            .backgroundColor(Theme.CARD)
            .borderRadius(Theme.RADIUS)
            .border({ width: 1, color: Theme.STROKE })

            // Link sniffing section
            if (this.effectiveCanSniff()) {
              Column({ space: 8 }) {
                Flex({ wrap: FlexWrap.Wrap }) {
                  this.capsuleBtn(
                    this.sniffing ? '查找中…' : '嗅探资源链接',
                    true,
                    false,
                    this.sniffing,
                    () => { this.runSniff(''); }
                  )
                  if (this.links.length > 1) {
                    this.capsuleBtn('复制全部', false, false, false, () => {
                      const all: string[] = [];
                      for (let i = 0; i < this.links.length; i++) {
                        all.push(this.links[i].uri);
                      }
                      this.copyText(all.join('\n'), '全部链接');
                    })
                  }
                }
                .width('100%')

                if (this.failedSources.length > 0) {
                  Flex({ wrap: FlexWrap.Wrap }) {
                    ForEach(this.failedSources, (src: string) => {
                      Text(`补查 ${src}`)
                        .fontSize(12)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(this.sniffing ? Theme.TEXT_FAINT : Theme.TEXT)
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                        .padding({ left: 12, right: 12, top: 7, bottom: 7 })
                        .backgroundColor(Theme.CARD)
                        .borderRadius(Theme.R_PILL)
                        .border({ width: 1, color: Theme.STROKE_HI })
                        .margin({ right: 8, bottom: 8 })
                        .onClick(() => {
                          if (!this.sniffing) {
                            this.runSniff(src);
                          }
                        })
                    }, (src: string) => src)
                    if (this.isAdminUser) {
                      this.capsuleBtn('修复站点', false, false, this.pairBusy, () => { this.onRepair(); })
                    }
                  }
                  .width('100%')
                }

                if (this.loadingLinks && this.links.length === 0 && !this.sniffing) {
                  Text('正在读取已有链接…').fontSize(12).fontColor(Theme.TEXT_DIM).width('100%')
                }
                if (this.sniffError.length > 0) {
                  Text(this.sniffError).fontSize(12).fontColor(Theme.GOLD).width('100%')
                } else if (this.skippedUnreleased) {
                  Text('尚未到发行日，可先追更。').fontSize(12).fontColor(Theme.TEXT_DIM).width('100%')
                } else if (this.sniffDone && this.links.length === 0 && !this.loadingLinks && !this.sniffing) {
                  Text('暂时没有可用链接。').fontSize(12).fontColor(Theme.TEXT_DIM).width('100%')
                }

                ForEach(this.links, (row: LinkRow, idx: number) => {
                  Row({ space: 10 }) {
                    Column({ space: 3 }) {
                      Text(safeResourceName(row.title, row.label, idx))
                        .fontSize(13)
                        .fontColor(Theme.TEXT)
                        .maxLines(2)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                        .width('100%')
                      if (safeSizeText(row.sizeText).length > 0) {
                        Text(safeSizeText(row.sizeText))
                          .fontSize(11)
                          .fontColor(Theme.TEXT_DIM)
                          .maxLines(1)
                          .textOverflow({ overflow: TextOverflow.Ellipsis })
                          .width('100%')
                      }
                    }
                    .layoutWeight(1)

                    Text('复制')
                      .fontSize(12)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.ACCENT_INK)
                  }
                  .width('100%')
                  .padding(12)
                  .backgroundColor(Theme.CARD_HI)
                  .borderRadius(Theme.RADIUS)
                  .border({ width: 1, color: Theme.STROKE })
                  .onClick(() => { this.copyText(row.uri, '链接'); })
                }, (row: LinkRow) => row.uri)
              }
              .width('100%')
            }

            // Admin existing file match section
            if (this.isAdminUser) {
              Divider().color(Theme.STROKE).strokeWidth(1)

              Column({ space: 8 }) {
                ForEach(this.assignedFiles, (f: FileRow) => {
                  Row({ space: 8 }) {
                    Text(`已指定 · ${displayFileName(f.file)}`)
                      .fontSize(12)
                      .fontColor(Theme.TEXT)
                      .maxLines(2)
                      .textOverflow({ overflow: TextOverflow.Ellipsis })
                      .layoutWeight(1)
                    Text(this.pairBusy ? '处理中…' : '撤销指定')
                      .fontSize(12)
                      .fontColor(this.pairBusy ? Theme.TEXT_FAINT : Theme.ACCENT_INK)
                      .padding({ left: 10, right: 10, top: 6, bottom: 6 })
                      .backgroundColor(Theme.CARD_HI)
                      .borderRadius(Theme.R_PILL)
                      .border({ width: 1, color: Theme.STROKE_HI })
                      .onClick(() => { this.confirmAndAssign(f, true); })
                  }
                  .width('100%')
                  .padding(10)
                  .backgroundColor(Theme.CARD)
                  .borderRadius(Theme.RADIUS)
                  .border({ width: 1, color: Theme.STROKE })
                }, (f: FileRow) => `assigned_${f.id}_${f.version}`)

                Flex({ wrap: FlexWrap.Wrap }) {
                  this.capsuleBtn(
                    this.filesOpen ? '收起查找' : '指定库内文件',
                    false,
                    this.filesOpen,
                    this.pairBusy,
                    () => { this.toggleFilesPanel(); }
                  )
                }
                .width('100%')

                if (this.filesOpen) {
                  Row({ space: 8 }) {
                    TextInput({ text: this.queryInput, placeholder: '搜原文件名、片名或番号' })
                      .layoutWeight(1)
                      .height(38)
                      .maxLength(128)
                      .fontSize(13)
                      .fontColor(Theme.TEXT)
                      .placeholderColor(Theme.TEXT_FAINT)
                      .backgroundColor(Theme.BG)
                      .borderRadius(Theme.RADIUS)
                      .border({ width: 1, color: Theme.STROKE })
                      .enterKeyType(EnterKeyType.Search)
                      .onChange((val: string) => { this.queryInput = val; })
                      .onSubmit(() => { this.searchFiles(true, 0); })
                    Text('查找')
                      .fontSize(13)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(this.filesLoading ? Theme.TEXT_FAINT : Theme.ON_ACCENT)
                      .padding({ left: 14, right: 14, top: 9, bottom: 9 })
                      .backgroundColor(Theme.ACCENT)
                      .borderRadius(Theme.RADIUS)
                      .onClick(() => {
                        if (!this.filesLoading) {
                          this.searchFiles(true, 0);
                        }
                      })
                  }
                  .width('100%')

                  if (this.queryHint.length > 0) {
                    Text(this.queryHint).fontSize(12).fontColor(Theme.TEXT_DIM).width('100%')
                  } else if (this.filesLoading) {
                    Text('正在查找…').fontSize(12).fontColor(Theme.TEXT_DIM).width('100%')
                  } else if (this.filesError.length > 0) {
                    Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                      Text(this.filesError).fontSize(12).fontColor(Theme.GOLD).margin({ right: 8, bottom: 4 })
                      this.capsuleBtn('重试', false, false, false, () => {
                        this.searchFiles(false, this.offsetHistory[this.offsetHistory.length - 1]);
                      })
                    }
                    .width('100%')
                  } else if (this.activeQuery.length > 0 && this.fileItems.length === 0) {
                    Text('没在其他条目中找到在线文件，可试试原文件名中的几个字。')
                      .fontSize(12)
                      .fontColor(Theme.TEXT_DIM)
                      .width('100%')
                  }

                  if (!this.filesLoading && this.filesError.length === 0) {
                    ForEach(this.fileItems, (f: FileRow) => {
                      Row({ space: 8 }) {
                        Column({ space: 4 }) {
                          Text(displayFileName(f.file))
                            .fontSize(13)
                            .fontWeight(FontWeight.Medium)
                            .fontColor(Theme.TEXT)
                            .maxLines(2)
                            .textOverflow({ overflow: TextOverflow.Ellipsis })
                            .width('100%')
                          if (fileMeta(f).length > 0) {
                            Text(fileMeta(f))
                              .fontSize(11)
                              .fontColor(Theme.TEXT_DIM)
                              .maxLines(2)
                              .textOverflow({ overflow: TextOverflow.Ellipsis })
                              .width('100%')
                          }
                          Text(`当前归属 · ${ownerLabel(f)}`)
                            .fontSize(11)
                            .fontColor(Theme.ACCENT_INK)
                            .maxLines(2)
                            .textOverflow({ overflow: TextOverflow.Ellipsis })
                            .width('100%')
                        }
                        .layoutWeight(1)

                        if (f.assigned) {
                          Text('已手动指定')
                            .fontSize(11)
                            .fontColor(Theme.TEXT_FAINT)
                        } else {
                          Text(this.pairBusy ? '处理中…' : '选择')
                            .fontSize(12)
                            .fontWeight(FontWeight.Medium)
                            .fontColor(this.pairBusy ? Theme.TEXT_FAINT : Theme.TEXT)
                            .padding({ left: 12, right: 12, top: 6, bottom: 6 })
                            .backgroundColor(Theme.CARD)
                            .borderRadius(Theme.R_PILL)
                            .border({ width: 1, color: Theme.STROKE_HI })
                            .onClick(() => { this.confirmAndAssign(f, false); })
                        }
                      }
                      .width('100%')
                      .alignItems(VerticalAlign.Top)
                      .padding(12)
                      .backgroundColor(Theme.CARD_HI)
                      .borderRadius(Theme.RADIUS)
                      .border({ width: 1, color: Theme.STROKE })
                    }, (f: FileRow) => `file_${f.id}_${f.assigned ? 1 : 0}_${f.version}`)
                  }

                  if (this.hasPrevPage || this.filesMore) {
                    Flex({ wrap: FlexWrap.Wrap }) {
                      if (this.hasPrevPage) {
                        this.capsuleBtn('上一页', false, false, this.filesLoading, () => { this.goPrevPage(); })
                      }
                      if (this.filesMore) {
                        this.capsuleBtn('下一页', false, false, this.filesLoading, () => { this.goNextPage(); })
                      }
                    }
                    .width('100%')
                  }
                }

                if (this.pairError.length > 0) {
                  Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                    Text(this.pairError)
                      .fontSize(12)
                      .fontColor(Theme.DANGER)
                      .margin({ right: 8, bottom: 4 })
                    this.capsuleBtn('刷新核实', false, false, this.pairBusy, () => {
                      this.refreshAfterPairError();
                    })
                  }
                  .width('100%')
                }
              }
              .width('100%')
            }
          }
        }
        .width('100%')
        .padding({ left: Theme.PAGE_PAD, right: Theme.PAGE_PAD, top: Theme.G_M, bottom: Theme.pageBottomSafe() })
      }
      .width('100%')
      .layoutWeight(1)
      .align(Alignment.Top)
      .scrollBar(BarState.Auto)
    }
    .width('100%')
    .height('100%')
    .backgroundColor(Theme.BG_RAISED)
  }
}
