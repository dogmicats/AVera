import { router } from '@kit.ArkUI';
import { httpGet, httpPost } from '../common/Http';
import { AccountSession, Store } from '../common/Store';
import { Theme } from '../common/Theme';
import { DetailParams } from '../common/Types';
import { sizeText } from '../common/Util';

interface LocalCopyTarget {
  key?: string;
  library_key?: string;
  name?: string;
  label?: string;
  title?: string;
  free_bytes?: number;
  available_bytes?: number;
  can_write?: boolean;
  ready?: boolean;
  reason?: string;
  message?: string;
}

interface LocalCopySource {
  source_id?: number;
  id?: number;
  file_id?: number;
  file_key?: string;
  filename?: string;
  name?: string;
  source_title?: string;
  title?: string;
  label?: string;
  version_label?: string;
  part_group?: number;
  part_number?: number;
  part_count?: number;
  definition?: string;
  library_name?: string;
  source_library_name?: string;
  library?: string;
  size_bytes?: number;
  size?: number;
  duration?: number;
  can_copy?: boolean;
  copyable?: boolean;
  can_save?: boolean;
  reason?: string;
  blocked_reason?: string;
  message?: string;
  choice?: string;
  target_keys?: string[];
  is_local?: boolean;
  already_local?: boolean;
  uses_cloud_traffic?: boolean;
  cloud_traffic?: boolean;
  is_cloud?: boolean;
  is_remote?: boolean;
  remote?: boolean;
  source_type?: string;
  storage_type?: string;
}

interface LocalCopyJob {
  job_id?: string;
  id?: string;
  item_id?: number;
  source_id?: number;
  number?: string;
  title?: string;
  filename?: string;
  source_title?: string;
  part_group?: number;
  part_number?: number;
  part_count?: number;
  version_label?: string;
  source_label?: string;
  label?: string;
  target_library_key?: string;
  target_library_name?: string;
  target_name?: string;
  state?: string;
  pausing?: boolean;
  can_pause?: boolean;
  can_retry?: boolean;
  can_discard?: boolean;
  bytes_done?: number;
  verify_only?: boolean;
  bytes_copied?: number;
  copied_bytes?: number;
  done_bytes?: number;
  bytes_total?: number;
  total_bytes?: number;
  size_bytes?: number;
  resume_bytes?: number;
  progress?: number;
  percent?: number;
  rate_bps?: number | null;
  eta_seconds?: number | null;
  message?: string;
  error?: string;
  status_message?: string;
  reason?: string;
  created_at?: string;
  updated_at?: string;
}

interface LocalCopyQueueSnapshot {
  current?: LocalCopyJob | null;
  waiting?: number;
  next_titles?: string[];
  paused?: number;
  failed?: number;
}

interface LocalCopyCounts {
  all?: number;
  active?: number;
  attention?: number;
  ready?: number;
}

interface LocalCopyListResp {
  ok?: boolean;
  can_manage?: boolean;
  item_id?: number;
  targets?: LocalCopyTarget[];
  sources?: LocalCopySource[];
  jobs?: LocalCopyJob[];
  items?: LocalCopyJob[];
  counts?: LocalCopyCounts;
  queue?: LocalCopyQueueSnapshot | null;
  has_more?: boolean;
  max_choices?: number;
  message?: string;
  error?: string;
  detail?: string;
}

interface LocalCopySingleSubmitReq {
  item_id: number;
  source_id: number;
  target_library_key: string;
  choice: string;
}

interface LocalCopySingleSubmitResp {
  ok?: boolean;
  existing?: boolean;
  created?: boolean;
  submitted?: number;
  job?: LocalCopyJob;
  job_id?: string;
  id?: string;
  state?: string;
  message?: string;
  error?: string;
  detail?: string;
}

interface LocalCopyJobActionResp {
  ok?: boolean;
  job?: LocalCopyJob;
  job_id?: string;
  id?: string;
  item_id?: number;
  source_id?: number;
  number?: string;
  title?: string;
  filename?: string;
  source_title?: string;
  part_group?: number;
  part_number?: number;
  part_count?: number;
  label?: string;
  target_library_key?: string;
  target_library_name?: string;
  target_name?: string;
  state?: string;
  pausing?: boolean;
  can_pause?: boolean;
  can_retry?: boolean;
  can_discard?: boolean;
  bytes_done?: number;
  verify_only?: boolean;
  bytes_copied?: number;
  copied_bytes?: number;
  done_bytes?: number;
  bytes_total?: number;
  total_bytes?: number;
  size_bytes?: number;
  resume_bytes?: number;
  progress?: number;
  percent?: number;
  rate_bps?: number | null;
  eta_seconds?: number | null;
  updated_at?: string;
  message?: string;
  error?: string;
  detail?: string;
}

interface LocalCopyDiscardResp {
  ok?: boolean;
  message?: string;
  error?: string;
  detail?: string;
}

interface LocalCopyControlReq {
  action: string;
  job_ids: string[];
}

interface LocalCopyControlReject {
  job_id?: string;
  message?: string;
}

interface LocalCopyControlResp {
  ok?: boolean;
  accepted?: string[];
  rejected?: LocalCopyControlReject[];
  message?: string;
  error?: string;
  detail?: string;
}

interface LocalCopyBatchActor {
  id?: number;
  name?: string;
  works?: number;
}

interface LocalCopyBatchItem {
  item_id?: number;
  number?: string;
  title?: string;
  has_local?: boolean;
  sources?: LocalCopySource[];
}

interface LocalCopyBatchQueryResp {
  ok?: boolean;
  can_manage?: boolean;
  actors?: LocalCopyBatchActor[];
  actor?: LocalCopyBatchActor | null;
  targets?: LocalCopyTarget[];
  items?: LocalCopyBatchItem[];
  matched?: number;
  total?: number;
  has_more?: boolean;
  max_choices?: number;
  message?: string;
  error?: string;
  detail?: string;
}

interface LocalCopyBatchSubmitItem {
  item_id: number;
  source_id: number;
  target_library_key: string;
  choice: string;
}

interface LocalCopyBatchSubmitReq {
  items: LocalCopyBatchSubmitItem[];
}

interface LocalCopyBatchReject {
  source_id?: number;
  message?: string;
}

interface LocalCopyBatchSubmitResp {
  ok?: boolean;
  submitted?: number;
  existing?: number;
  rejected?: LocalCopyBatchReject[];
  jobs?: LocalCopyJob[];
  message?: string;
  error?: string;
  detail?: string;
}

interface LocalCopyBadge {
  text: string;
  color: string;
  bg: string;
}

interface BatchSelectionEntry {
  itemId: number;
  itemLabel: string;
  sourceId: number;
  sourceLabel: string;
  targetKey: string;
  choice: string;
  sizeBytes: number;
}

interface BatchSkipStats {
  applied: boolean;
  alreadyLocal: number;
  ambiguous: number;
  limitReached: number;
  selectedCount: number;
}

interface BatchSummaryStats {
  fileCount: number;
  itemCount: number;
  knownBytes: number;
  unknownCount: number;
  unselectedItemCount: number;
}

interface ResolvedRejectLine {
  key: string;
  label: string;
  reason: string;
}

interface BatchReceiptView {
  submitted: number;
  existing: number;
  rejected: ResolvedRejectLine[];
}

interface ControlReceiptView {
  action: string;
  acceptedCount: number;
  rejected: ResolvedRejectLine[];
}

const REQ_TIMEOUT_MS: number = 10000;
const POLL_INTERVAL_MS: number = 5000;
const RETURN_REFRESH_GAP_SEC: number = 2;
const DEFAULT_MAX_CHOICES: number = 1024;
const PAGE_LIMIT: number = 100;

function lcServerBase(): string {
  let base: string = Store.I.user ? Store.I.user.trim() : '';
  while (base.length > 0 && base.charAt(base.length - 1) === '/') {
    base = base.substring(0, base.length - 1);
  }
  return base;
}

function lcPad2(n: number): string {
  return n < 10 ? `0${n}` : `${n}`;
}

function lcStripPath(raw: string | undefined): string {
  if (raw === undefined || raw === null) {
    return '';
  }
  const trimmed: string = raw.trim();
  if (trimmed.length === 0) {
    return '';
  }
  let idx: number = trimmed.lastIndexOf('/');
  const bidx: number = trimmed.lastIndexOf('\\');
  if (bidx > idx) {
    idx = bidx;
  }
  return idx >= 0 ? trimmed.substring(idx + 1).trim() : trimmed;
}

function lcContainsSensitive(raw: string): boolean {
  const lower: string = raw.toLowerCase();
  if (lower.indexOf('http://') >= 0 || lower.indexOf('https://') >= 0 || lower.indexOf('://') >= 0) {
    return true;
  }
  if (lower.indexOf('traceback') >= 0 || lower.indexOf('exception') >= 0 || lower.indexOf('stack') >= 0 ||
    lower.indexOf('errno') >= 0 || lower.indexOf('sqlite') >= 0 || lower.indexOf('syntaxerror') >= 0 ||
    lower.indexOf('typeerror') >= 0 || lower.indexOf('referenceerror') >= 0) {
    return true;
  }
  if (lower.indexOf('bearer ') >= 0 || lower.indexOf('token=') >= 0 || lower.indexOf('secret') >= 0 ||
    lower.indexOf('apikey') >= 0 || lower.indexOf('api_key') >= 0 || lower.indexOf('password') >= 0 ||
    lower.indexOf('passwd') >= 0 || lower.indexOf('authorization') >= 0) {
    return true;
  }
  if (lower.indexOf('/mnt/') >= 0 || lower.indexOf('/volume') >= 0 || lower.indexOf('/var/') >= 0 ||
    lower.indexOf('/home/') >= 0 || lower.indexOf('/data/') >= 0 || lower.indexOf('/media/') >= 0 ||
    lower.indexOf('/srv/') >= 0 || lower.indexOf('/etc/') >= 0 || lower.indexOf('/usr/') >= 0 ||
    lower.indexOf('\\\\') >= 0 || /[a-z]:\\/i.test(raw)) {
    return true;
  }
  if (/\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b/.test(raw)) {
    return true;
  }
  return false;
}

function lcSanitizeText(raw: string | undefined, fallback: string): string {
  if (raw === undefined || raw === null) {
    return fallback;
  }
  const trimmed: string = raw.trim();
  if (trimmed.length === 0 || lcContainsSensitive(trimmed)) {
    return fallback;
  }
  return trimmed.length > 120 ? `${trimmed.substring(0, 117)}...` : trimmed;
}

function lcExtractRespErr(msg?: string, err?: string, detail?: string): string {
  if (msg !== undefined && msg.trim().length > 0) {
    return msg.trim();
  }
  if (err !== undefined && err.trim().length > 0) {
    return err.trim();
  }
  if (detail !== undefined && detail.trim().length > 0) {
    return detail.trim();
  }
  return '';
}

function lcIsLegacyUnsupported(raw: string): boolean {
  const lower: string = raw ? raw.trim().toLowerCase() : '';
  return lower.indexOf('404') >= 0 || lower.indexOf('405') >= 0 || lower.indexOf('501') >= 0 ||
    lower.indexOf('not found') >= 0 || lower.indexOf('method not allowed') >= 0;
}

function lcFriendlyError(raw: string, fallback: string): string {
  const trimmed: string = raw ? raw.trim() : '';
  const lower: string = trimmed.toLowerCase();
  if (lcIsLegacyUnsupported(trimmed)) {
    return '当前服务端暂不支持本地保存管理，请升级服务端后再试';
  }
  if (lower.indexOf('403') >= 0 || lower.indexOf('forbidden') >= 0 ||
    lower.indexOf('admin') >= 0 || lower.indexOf('权限') >= 0) {
    return '当前账号无本地保存管理权限';
  }
  if (lower.indexOf('401') >= 0 || lower.indexOf('unauthorized') >= 0 ||
    lower.indexOf('token') >= 0 || lower.indexOf('登录') >= 0) {
    return '登录状态已失效，请重新登录后再试';
  }
  if (lower.indexOf('timeout') >= 0 || lower.indexOf('timed out') >= 0 || lower.indexOf('超时') >= 0) {
    return '请求超时，请检查网络连接后重试';
  }
  if (lower.indexOf('network') >= 0 || lower.indexOf('connect') >= 0 ||
    lower.indexOf('refused') >= 0 || lower.indexOf('socket') >= 0 ||
    lower.indexOf('dns') >= 0 || lower.indexOf('http ') >= 0) {
    return '无法连接服务器，请检查连接后重试';
  }
  return lcSanitizeText(trimmed, fallback);
}

function lcFormatTime(raw: string | undefined): string {
  if (raw === undefined || raw === null) {
    return '';
  }
  const s: string = raw.trim();
  if (s.length === 0) {
    return '';
  }
  let ms: number = 0;
  const num: number = Number(s);
  if (!Number.isNaN(num) && num > 0) {
    ms = num > 100000000000 ? num : num * 1000;
  } else {
    ms = Date.parse(s);
  }
  if (Number.isNaN(ms) || ms <= 0) {
    return '';
  }
  const now: number = Date.now();
  const diff: number = Math.floor((now - ms) / 1000);
  if (diff >= 0 && diff < 60) {
    return '刚刚';
  }
  if (diff >= 60 && diff < 3600) {
    return `${Math.floor(diff / 60)}分钟前`;
  }
  const d: Date = new Date(ms);
  const t: Date = new Date(now);
  const hm: string = `${lcPad2(d.getHours())}:${lcPad2(d.getMinutes())}`;
  if (d.getFullYear() === t.getFullYear() && d.getMonth() === t.getMonth() && d.getDate() === t.getDate()) {
    return hm;
  }
  return `${lcPad2(d.getMonth() + 1)}-${lcPad2(d.getDate())} ${hm}`;
}

function lcFormatUnixTime(sec: number): string {
  if (sec <= 0 || Number.isNaN(sec)) {
    return '';
  }
  return lcFormatTime(`${sec}`);
}

function lcTargetKey(t: LocalCopyTarget): string {
  if (t.key !== undefined && t.key.trim().length > 0) {
    return t.key.trim();
  }
  if (t.library_key !== undefined && t.library_key.trim().length > 0) {
    return t.library_key.trim();
  }
  return '';
}

function lcTargetName(t: LocalCopyTarget): string {
  if (t.name !== undefined && t.name.trim().length > 0) {
    return lcSanitizeText(t.name, '目标片库');
  }
  if (t.label !== undefined && t.label.trim().length > 0) {
    return lcSanitizeText(t.label, '目标片库');
  }
  if (t.title !== undefined && t.title.trim().length > 0) {
    return lcSanitizeText(t.title, '目标片库');
  }
  const key: string = lcTargetKey(t);
  return key.length > 0 ? lcSanitizeText(key, '目标片库') : '目标片库';
}

function lcTargetFreeBytes(t: LocalCopyTarget): number {
  if (t.free_bytes !== undefined && t.free_bytes > 0) {
    return t.free_bytes;
  }
  if (t.available_bytes !== undefined && t.available_bytes > 0) {
    return t.available_bytes;
  }
  return 0;
}

function lcFindTargetName(targets: LocalCopyTarget[], key: string): string {
  const k: string = key.trim();
  for (let i: number = 0; i < targets.length; i++) {
    if (lcTargetKey(targets[i]) === k) {
      return lcTargetName(targets[i]);
    }
  }
  return k.length > 0 ? '指定片库' : '未选择片库';
}

function lcSourceId(s: LocalCopySource): number {
  if (s.source_id !== undefined && s.source_id > 0) {
    return s.source_id;
  }
  if (s.id !== undefined && s.id > 0) {
    return s.id;
  }
  if (s.file_id !== undefined && s.file_id > 0) {
    return s.file_id;
  }
  return 0;
}

function lcSourceSize(s: LocalCopySource): number {
  if (s.size_bytes !== undefined && s.size_bytes > 0) {
    return s.size_bytes;
  }
  if (s.size !== undefined && s.size > 0) {
    return s.size;
  }
  return 0;
}

function lcSourceFilename(s: LocalCopySource): string {
  const fn: string = lcStripPath(s.filename);
  if (fn.length > 0) {
    return fn;
  }
  return lcStripPath(s.name);
}

function lcSourcePartText(group?: number, num?: number, count?: number): string {
  if (num === undefined || num <= 0) {
    return '';
  }
  const gText: string = group !== undefined && group > 1 ? `第 ${group} 组 · ` : '';
  const cText: string = count !== undefined && count > 1 ? `（共 ${count} 段）` : '';
  return `${gText}第 ${num} 段${cText}`;
}

function lcSourceDisplayTitle(s: LocalCopySource): string {
  if (s.source_title !== undefined && s.source_title.trim().length > 0) {
    return lcSanitizeText(s.source_title, '视频版本');
  }
  const partText: string = lcSourcePartText(s.part_group, s.part_number, s.part_count);
  if (partText.length > 0) {
    return partText;
  }
  if (s.version_label !== undefined && s.version_label.trim().length > 0) {
    return lcSanitizeText(s.version_label, '视频版本');
  }
  if (s.label !== undefined && s.label.trim().length > 0) {
    return lcSanitizeText(s.label, '视频版本');
  }
  if (s.title !== undefined && s.title.trim().length > 0) {
    return lcSanitizeText(s.title, '视频版本');
  }
  const fn: string = lcSourceFilename(s);
  if (fn.length > 0) {
    return fn;
  }
  const sid: number = lcSourceId(s);
  return sid > 0 ? `版本 #${sid}` : '视频版本';
}

function lcSourceLibraryName(s: LocalCopySource): string {
  if (s.library_name !== undefined && s.library_name.trim().length > 0) {
    return lcSanitizeText(s.library_name, '');
  }
  if (s.source_library_name !== undefined && s.source_library_name.trim().length > 0) {
    return lcSanitizeText(s.source_library_name, '');
  }
  if (s.library !== undefined && s.library.trim().length > 0) {
    return lcSanitizeText(s.library, '');
  }
  return '';
}

function lcSourceChoice(s: LocalCopySource): string {
  return s.choice !== undefined ? s.choice.trim() : '';
}

function lcItemSourceCanSave(s: LocalCopySource, targetKey: string, hasTargets: boolean): boolean {
  if (!hasTargets || targetKey.trim().length === 0 || lcSourceId(s) <= 0) {
    return false;
  }
  if (s.can_copy === false || s.copyable === false || s.can_save === false) {
    return false;
  }
  if (lcSourceChoice(s).length === 0) {
    return false;
  }
  if (s.target_keys !== undefined && Array.isArray(s.target_keys)) {
    return s.target_keys.indexOf(targetKey) >= 0;
  }
  return s.can_copy === true || s.copyable === true || s.can_save === true;
}

function lcBatchSourceCanSave(s: LocalCopySource, targetKey: string, hasTargets: boolean): boolean {
  if (!hasTargets || targetKey.trim().length === 0 || lcSourceId(s) <= 0) {
    return false;
  }
  if (s.can_copy === false || s.copyable === false || s.can_save === false) {
    return false;
  }
  if (lcSourceChoice(s).length === 0) {
    return false;
  }
  if (s.target_keys !== undefined && Array.isArray(s.target_keys)) {
    return s.target_keys.indexOf(targetKey) >= 0;
  }
  return true;
}

function lcSourceBlockedReason(s: LocalCopySource, targetKey: string, targets: LocalCopyTarget[]): string {
  const raw: string = lcExtractRespErr(s.reason, s.blocked_reason, s.message);
  if (raw.length > 0) {
    return lcSanitizeText(raw, '当前版本暂不可保存到所选片库');
  }
  if (targets.length === 0) {
    return '尚未配置可接收副本的本地片库';
  }
  if (s.is_local === true || s.already_local === true) {
    return '该版本已在本地片库中';
  }
  if (s.target_keys !== undefined && Array.isArray(s.target_keys)) {
    if (s.target_keys.length === 0) {
      return '当前没有可接收该版本的目标片库';
    }
    if (targetKey.length > 0 && s.target_keys.indexOf(targetKey) < 0) {
      const altName: string = lcFindTargetName(targets, s.target_keys[0]);
      return `不可存到当前所选片库，可切换到「${altName}」`;
    }
  }
  if (lcSourceChoice(s).length === 0) {
    return '当前版本缺少保存凭据，请刷新后再试';
  }
  return '当前版本暂不可保存';
}

function lcSourceUsesCloud(s: LocalCopySource): boolean {
  if (s.uses_cloud_traffic === true || s.cloud_traffic === true || s.is_cloud === true ||
    s.is_remote === true || s.remote === true) {
    return true;
  }
  if (s.uses_cloud_traffic === false || s.cloud_traffic === false || s.is_local === true) {
    return false;
  }
  const st: string = (s.source_type ? s.source_type : (s.storage_type ? s.storage_type : '')).toLowerCase();
  if (st.indexOf('cloud') >= 0 || st.indexOf('strm') >= 0 || st.indexOf('remote') >= 0 ||
    st.indexOf('115') >= 0 || st.indexOf('cd2') >= 0 || st.indexOf('alist') >= 0 || st.indexOf('openlist') >= 0) {
    return true;
  }
  return true;
}

function lcSourceCloudNotice(s: LocalCopySource): string {
  if (s.uses_cloud_traffic === false || s.cloud_traffic === false) {
    return '服务端片库间复制，原片保留，不占用本机离线空间';
  }
  if (lcSourceUsesCloud(s)) {
    return '网盘片源复制会消耗服务端网盘流量，原片保留，不占用本机离线空间';
  }
  return '原片保留，不占用本机离线空间';
}

function lcJobId(j: LocalCopyJob): string {
  if (j.job_id !== undefined && j.job_id.trim().length > 0) {
    return j.job_id.trim();
  }
  if (j.id !== undefined && j.id.trim().length > 0) {
    return j.id.trim();
  }
  return '';
}

function lcJobState(j: LocalCopyJob): string {
  return j.state !== undefined ? j.state : '';
}

function lcJobTitle(j: LocalCopyJob): string {
  const num: string = j.number !== undefined ? j.number.trim() : '';
  const title: string = j.title !== undefined ? lcSanitizeText(j.title, '') : '';
  if (num.length > 0 && title.length > 0 && title !== num) {
    return `${num} · ${title}`;
  }
  if (title.length > 0) {
    return title;
  }
  if (num.length > 0) {
    return num;
  }
  return j.item_id !== undefined && j.item_id > 0 ? `影片 #${j.item_id}` : '未命名影片';
}

function lcJobSourceLabel(j: LocalCopyJob): string {
  if (j.label !== undefined && j.label.trim().length > 0) {
    return lcSanitizeText(j.label, '视频版本');
  }
  if (j.source_title !== undefined && j.source_title.trim().length > 0) {
    return lcSanitizeText(j.source_title, '视频版本');
  }
  const partText: string = lcSourcePartText(j.part_group, j.part_number, j.part_count);
  if (partText.length > 0) {
    return partText;
  }
  if (j.version_label !== undefined && j.version_label.trim().length > 0) {
    return lcSanitizeText(j.version_label, '视频版本');
  }
  if (j.source_label !== undefined && j.source_label.trim().length > 0) {
    return lcSanitizeText(j.source_label, '视频版本');
  }
  const fn: string = lcStripPath(j.filename);
  if (fn.length > 0) {
    return fn;
  }
  return j.source_id !== undefined && j.source_id > 0 ? `版本 #${j.source_id}` : '';
}

function lcJobTargetName(j: LocalCopyJob, targets: LocalCopyTarget[]): string {
  if (j.target_library_name !== undefined && j.target_library_name.trim().length > 0) {
    return lcSanitizeText(j.target_library_name, '目标片库');
  }
  if (j.target_name !== undefined && j.target_name.trim().length > 0) {
    return lcSanitizeText(j.target_name, '目标片库');
  }
  if (j.target_library_key !== undefined && j.target_library_key.trim().length > 0) {
    return lcFindTargetName(targets, j.target_library_key);
  }
  return '';
}

function lcJobCopiedBytes(j: LocalCopyJob): number {
  if (j.bytes_done !== undefined && j.bytes_done >= 0) {
    return j.bytes_done;
  }
  if (j.bytes_copied !== undefined && j.bytes_copied > 0) {
    return j.bytes_copied;
  }
  if (j.copied_bytes !== undefined && j.copied_bytes > 0) {
    return j.copied_bytes;
  }
  if (j.done_bytes !== undefined && j.done_bytes > 0) {
    return j.done_bytes;
  }
  return 0;
}

function lcJobTotalBytes(j: LocalCopyJob): number {
  if (j.bytes_total !== undefined && j.bytes_total > 0) {
    return j.bytes_total;
  }
  if (j.total_bytes !== undefined && j.total_bytes > 0) {
    return j.total_bytes;
  }
  if (j.size_bytes !== undefined && j.size_bytes > 0) {
    return j.size_bytes;
  }
  return 0;
}

function lcJobResumeBytes(j: LocalCopyJob): number {
  if (j.resume_bytes !== undefined && j.resume_bytes > 0) {
    return j.resume_bytes;
  }
  return 0;
}

function lcJobProgressRatio(j: LocalCopyJob): number {
  const total: number = lcJobTotalBytes(j);
  const copied: number = lcJobCopiedBytes(j);
  if (total > 0 && copied > 0) {
    return Math.max(0, Math.min(1, copied / total));
  }
  if (j.progress !== undefined && j.progress > 0) {
    return j.progress > 1 ? Math.max(0, Math.min(1, j.progress / 100)) : Math.max(0, Math.min(1, j.progress));
  }
  if (j.percent !== undefined && j.percent > 0) {
    return Math.max(0, Math.min(1, j.percent / 100));
  }
  return lcJobState(j) === 'ready' ? 1 : 0;
}

function lcJobIsActive(j: LocalCopyJob): boolean {
  if (j.pausing === true) {
    return true;
  }
  const st: string = lcJobState(j);
  return st === 'queued' || st === 'copying' || st === 'checking' || st === 'indexing';
}

function lcIsQueueCurrentState(j: LocalCopyJob | null | undefined): boolean {
  if (j === undefined || j === null) {
    return false;
  }
  const st: string = lcJobState(j);
  return st === 'copying' || st === 'checking' || st === 'indexing';
}

function lcFormatRate(bps: number | null | undefined): string {
  if (bps === undefined || bps === null || !Number.isFinite(bps) || bps <= 0) {
    return '';
  }
  return `${sizeText(bps)}/s`;
}

function lcFormatEta(sec: number | null | undefined): string {
  if (sec === undefined || sec === null || !Number.isFinite(sec) || sec <= 0) {
    return '';
  }
  const totalSec: number = Math.ceil(sec);
  if (totalSec < 60) {
    return `约 ${totalSec} 秒`;
  }
  const mins: number = Math.floor(totalSec / 60);
  const remSec: number = totalSec % 60;
  if (mins < 60) {
    return remSec > 0 ? `约 ${mins} 分 ${remSec} 秒` : `约 ${mins} 分钟`;
  }
  const hours: number = Math.floor(mins / 60);
  const remMin: number = mins % 60;
  return remMin > 0 ? `约 ${hours} 小时 ${remMin} 分` : `约 ${hours} 小时`;
}

function lcJobPercent(j: LocalCopyJob): number {
  const total: number = lcJobTotalBytes(j);
  if (total > 0 && lcJobCopiedBytes(j) >= total) {
    return 100;
  }
  return Math.min(99, Math.floor(lcJobProgressRatio(j) * 100));
}

function lcContinueLabel(j: LocalCopyJob): string {
  if (j.verify_only === true) {
    return '重新核对';
  }
  if (lcJobResumeBytes(j) > 0) {
    return '继续复制';
  }
  return lcJobState(j) === 'paused' ? '开始复制' : '重新复制';
}

function lcJobStageHint(j: LocalCopyJob): string {
  if (j.pausing === true) {
    return '正在等当前一小段写完';
  }
  const st: string = lcJobState(j);
  if (st === 'checking') {
    return '正在校验文件，校验通过后入库';
  }
  if (st === 'indexing') {
    return '正在写入本地片库';
  }
  if (st === 'copying' && lcJobPercent(j) === 100) {
    return '复制完成，还需校验和入库';
  }
  return '';
}

function lcJobUnknownSizeText(j: LocalCopyJob): string {
  const copied: number = lcJobCopiedBytes(j);
  if (copied > 0) {
    return `已传输 ${sizeText(copied)} · 总大小未知`;
  }
  return '文件大小未知，等待服务端回报进度';
}

function lcJobStateBadge(j: LocalCopyJob): LocalCopyBadge {
  if (j.pausing === true) {
    return { text: '正在暂停', color: Theme.GOLD, bg: Theme.alphaOf(Theme.GOLD, 0.16) };
  }
  const st: string = lcJobState(j);
  if (st === 'queued') {
    return { text: '排队中', color: Theme.GOLD, bg: Theme.alphaOf(Theme.GOLD, 0.16) };
  }
  if (st === 'copying') {
    return { text: '复制中', color: Theme.ACCENT_INK, bg: Theme.ACCENT_SOFT };
  }
  if (st === 'checking') {
    return { text: '核对中', color: Theme.ACCENT_INK, bg: Theme.ACCENT_SOFT };
  }
  if (st === 'indexing') {
    return { text: '入库中', color: Theme.ACCENT_INK, bg: Theme.ACCENT_SOFT };
  }
  if (st === 'ready') {
    return { text: '已保存', color: Theme.ACCENT_INK, bg: Theme.ACCENT_SOFT };
  }
  if (st === 'paused') {
    return { text: '已暂停', color: Theme.GOLD, bg: Theme.alphaOf(Theme.GOLD, 0.16) };
  }
  if (st === 'failed') {
    return { text: '失败', color: Theme.DANGER, bg: Theme.alphaOf(Theme.DANGER, 0.16) };
  }
  return { text: '未知', color: Theme.TEXT_DIM, bg: Theme.CARD_HI };
}

function lcJobNote(j: LocalCopyJob): string {
  const raw: string = lcExtractRespErr(j.status_message, j.message, j.reason);
  if (raw.length > 0) {
    return lcSanitizeText(raw, '');
  }
  if (j.error !== undefined && j.error.trim().length > 0) {
    return lcSanitizeText(j.error, '任务处理未完成，可核对后重试');
  }
  return '';
}

function lcExtractJob(parsed: LocalCopyJobActionResp | null): LocalCopyJob | null {
  if (parsed === null) {
    return null;
  }
  if (parsed.job !== undefined && parsed.job !== null) {
    return parsed.job;
  }
  const jid: string = (parsed.job_id !== undefined && parsed.job_id.trim().length > 0)
    ? parsed.job_id.trim()
    : (parsed.id !== undefined ? parsed.id.trim() : '');
  if (jid.length === 0 && (parsed.state === undefined || parsed.state.length === 0)) {
    return null;
  }
  const job: LocalCopyJob = {
    job_id: jid,
    item_id: parsed.item_id,
    source_id: parsed.source_id,
    number: parsed.number,
    title: parsed.title,
    filename: parsed.filename,
    source_title: parsed.source_title,
    part_group: parsed.part_group,
    part_number: parsed.part_number,
    part_count: parsed.part_count,
    label: parsed.label,
    target_library_key: parsed.target_library_key,
    target_library_name: parsed.target_library_name,
    target_name: parsed.target_name,
    state: parsed.state,
    pausing: parsed.pausing,
    can_pause: parsed.can_pause,
    can_retry: parsed.can_retry,
    can_discard: parsed.can_discard,
    bytes_done: parsed.bytes_done,
    verify_only: parsed.verify_only,
    bytes_copied: parsed.bytes_copied,
    copied_bytes: parsed.copied_bytes,
    done_bytes: parsed.done_bytes,
    bytes_total: parsed.bytes_total,
    total_bytes: parsed.total_bytes,
    size_bytes: parsed.size_bytes,
    resume_bytes: parsed.resume_bytes,
    progress: parsed.progress,
    percent: parsed.percent,
    rate_bps: parsed.rate_bps,
    eta_seconds: parsed.eta_seconds,
    updated_at: parsed.updated_at,
    message: parsed.message
  };
  return job;
}

function lcMergeJob(prev: LocalCopyJob, next: LocalCopyJob): LocalCopyJob {
  const merged: LocalCopyJob = {
    job_id: lcJobId(next).length > 0 ? lcJobId(next) : lcJobId(prev),
    item_id: next.item_id !== undefined ? next.item_id : prev.item_id,
    source_id: next.source_id !== undefined ? next.source_id : prev.source_id,
    number: next.number !== undefined ? next.number : prev.number,
    title: next.title !== undefined ? next.title : prev.title,
    filename: next.filename !== undefined ? next.filename : prev.filename,
    source_title: next.source_title !== undefined ? next.source_title : prev.source_title,
    part_group: next.part_group !== undefined ? next.part_group : prev.part_group,
    part_number: next.part_number !== undefined ? next.part_number : prev.part_number,
    part_count: next.part_count !== undefined ? next.part_count : prev.part_count,
    version_label: next.version_label !== undefined ? next.version_label : prev.version_label,
    source_label: next.source_label !== undefined ? next.source_label : prev.source_label,
    label: next.label !== undefined ? next.label : prev.label,
    target_library_key: next.target_library_key !== undefined ? next.target_library_key : prev.target_library_key,
    target_library_name: next.target_library_name !== undefined ? next.target_library_name : prev.target_library_name,
    target_name: next.target_name !== undefined ? next.target_name : prev.target_name,
    state: next.state !== undefined ? next.state : prev.state,
    pausing: next.pausing !== undefined ? next.pausing : false,
    can_pause: next.can_pause !== undefined ? next.can_pause : prev.can_pause,
    can_retry: next.can_retry !== undefined ? next.can_retry : prev.can_retry,
    can_discard: next.can_discard !== undefined ? next.can_discard : prev.can_discard,
    bytes_done: next.bytes_done !== undefined ? next.bytes_done : prev.bytes_done,
    verify_only: next.verify_only !== undefined ? next.verify_only : prev.verify_only,
    bytes_copied: next.bytes_copied !== undefined ? next.bytes_copied : prev.bytes_copied,
    copied_bytes: next.copied_bytes !== undefined ? next.copied_bytes : prev.copied_bytes,
    done_bytes: next.done_bytes !== undefined ? next.done_bytes : prev.done_bytes,
    bytes_total: next.bytes_total !== undefined ? next.bytes_total : prev.bytes_total,
    total_bytes: next.total_bytes !== undefined ? next.total_bytes : prev.total_bytes,
    size_bytes: next.size_bytes !== undefined ? next.size_bytes : prev.size_bytes,
    resume_bytes: next.resume_bytes !== undefined ? next.resume_bytes : prev.resume_bytes,
    progress: next.progress !== undefined ? next.progress : prev.progress,
    percent: next.percent !== undefined ? next.percent : prev.percent,
    rate_bps: next.rate_bps !== undefined ? next.rate_bps : prev.rate_bps,
    eta_seconds: next.eta_seconds !== undefined ? next.eta_seconds : prev.eta_seconds,
    message: next.message !== undefined ? next.message : prev.message,
    error: next.error !== undefined ? next.error : prev.error,
    status_message: next.status_message !== undefined ? next.status_message : prev.status_message,
    reason: next.reason !== undefined ? next.reason : prev.reason,
    created_at: next.created_at !== undefined ? next.created_at : prev.created_at,
    updated_at: next.updated_at !== undefined ? next.updated_at : prev.updated_at
  };
  return merged;
}

function lcBatchItemSources(item: LocalCopyBatchItem): LocalCopySource[] {
  return item.sources !== undefined && Array.isArray(item.sources) ? item.sources : [];
}

function lcBatchItemId(item: LocalCopyBatchItem): number {
  return item.item_id !== undefined && item.item_id > 0 ? item.item_id : 0;
}

function lcUnambiguousSources(item: LocalCopyBatchItem, targetKey: string, hasTargets: boolean): LocalCopySource[] {
  if (item.has_local === true) {
    return [];
  }
  const rawList: LocalCopySource[] = lcBatchItemSources(item);
  const eligible: LocalCopySource[] = [];
  for (let i: number = 0; i < rawList.length; i++) {
    const s: LocalCopySource = rawList[i];
    if (s.is_local === true || s.already_local === true) {
      continue;
    }
    if (lcBatchSourceCanSave(s, targetKey, hasTargets)) {
      eligible.push(s);
    }
  }
  if (eligible.length === 0) {
    return [];
  }
  if (eligible.length === 1) {
    return eligible[0].part_number === undefined ? eligible : [];
  }
  let groupVal: number = -1;
  let hasGroup: boolean = false;
  const seenParts: number[] = [];
  for (let i: number = 0; i < eligible.length; i++) {
    const s: LocalCopySource = eligible[i];
    if (s.part_number === undefined || s.part_number <= 0 || s.part_number > eligible.length ||
      s.part_count !== eligible.length || !s.part_group || s.part_group < 1) {
      return [];
    }
    const g: number = s.part_group !== undefined && s.part_group > 0 ? s.part_group : 1;
    if (!hasGroup) {
      groupVal = g;
      hasGroup = true;
    } else if (g !== groupVal) {
      return [];
    }
    if (seenParts.indexOf(s.part_number) >= 0) {
      return [];
    }
    seenParts.push(s.part_number);
  }
  return eligible;
}

function lcBatchItemLabel(item: LocalCopyBatchItem): string {
  const num: string = item.number !== undefined ? item.number.trim() : '';
  const title: string = item.title !== undefined ? lcSanitizeText(item.title, '') : '';
  if (num.length > 0 && title.length > 0 && title !== num) {
    return `${num} · ${title}`;
  }
  if (title.length > 0) {
    return title;
  }
  if (num.length > 0) {
    return num;
  }
  const mid: number = lcBatchItemId(item);
  return mid > 0 ? `影片 #${mid}` : '影片';
}

function lcEmptySkipStats(): BatchSkipStats {
  const st: BatchSkipStats = {
    applied: false,
    alreadyLocal: 0,
    ambiguous: 0,
    limitReached: 0,
    selectedCount: 0
  };
  return st;
}

/**
 * 详情页管理员「本地保存」弹层组件：按选中 source_id 展示可保存与不可保存原因，
 * 明确确认后才提交保存到服务器本地片库，并展示本片任务控制与二次确认丢弃暂存。
 */
@Component
export struct LocalCopyItemSheet {
  @Prop @Watch('onItemChange') itemId: number = 0;
  @Prop itemNumber: string = '';
  @Prop itemTitle: string = '';
  @Prop initialSourceId: number = 0;
  @Prop @Watch('onPageVisibleChange') pageVisible: boolean = true;
  onClose: () => void = () => {};
  onOpenAll: (() => void) | undefined = undefined;

  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('averaUserName') @Watch('syncIdentity') accountName: string = '';
  @StorageProp('averaIsAdmin') @Watch('syncIdentity') adminRole: boolean = false;

  @State isAdminNow: boolean = false;
  @State canManage: boolean = false;
  @State legacyUnsupported: boolean = false;
  @State loading: boolean = false;
  @State actingKey: string = '';
  @State targets: LocalCopyTarget[] = [];
  @State sources: LocalCopySource[] = [];
  @State jobs: LocalCopyJob[] = [];
  @State selectedTargetKey: string = '';
  @State selectedSourceId: number = 0;
  @State confirmSubmitOpen: boolean = false;
  @State expandedDangerJobId: string = '';
  @State pendingDiscardJob: LocalCopyJob | null = null;
  @State errorText: string = '';
  @State noticeText: string = '';
  @State lastLoadedAt: number = 0;

  private alive: boolean = false;
  private areaVisible: boolean = true;
  private reqSeq: number = 0;
  private pollTimer: number = -1;
  private boundSession: AccountSession = Store.I.captureSession();

  aboutToAppear(): void {
    this.alive = true;
    this.selectedSourceId = this.initialSourceId > 0 ? this.initialSourceId : 0;
    this.syncIdentity();
    if (this.isAdminNow && this.itemId > 0) {
      this.loadItem(false);
    }
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.stopPoll();
    this.reqSeq += 1;
  }

  private onItemChange(): void {
    if (!this.alive) {
      return;
    }
    this.resetData();
    this.selectedSourceId = this.initialSourceId > 0 ? this.initialSourceId : 0;
    this.syncIdentity();
    if (this.isAdminNow && this.itemId > 0) {
      this.loadItem(false);
    }
  }

  private onPageVisibleChange(): void {
    if (!this.alive) {
      return;
    }
    if (!this.pageVisible) {
      this.stopPoll();
      return;
    }
    this.syncIdentity();
    if (this.isAdminNow && this.itemId > 0 && !this.isBusy()) {
      this.loadItem(true);
    }
  }

  private isVisibleNow(): boolean {
    return this.alive && this.pageVisible && this.areaVisible;
  }

  private stopPoll(): void {
    if (this.pollTimer >= 0) {
      clearTimeout(this.pollTimer);
      this.pollTimer = -1;
    }
  }

  private resetData(): void {
    this.stopPoll();
    this.reqSeq += 1;
    this.canManage = false;
    this.legacyUnsupported = false;
    this.loading = false;
    this.actingKey = '';
    this.targets = [];
    this.sources = [];
    this.jobs = [];
    this.selectedTargetKey = '';
    this.selectedSourceId = 0;
    this.confirmSubmitOpen = false;
    this.expandedDangerJobId = '';
    this.pendingDiscardJob = null;
    this.errorText = '';
    this.noticeText = '';
    this.lastLoadedAt = 0;
  }

  private syncIdentity(): void {
    if (!this.alive) {
      return;
    }
    const admin: boolean = Store.I.me !== undefined && Store.I.isAdmin();
    if (!Store.I.isSessionCurrent(this.boundSession) || !admin) {
      this.boundSession = Store.I.captureSession();
      this.resetData();
      this.isAdminNow = admin;
      if (!admin) {
        this.onClose();
      }
      return;
    }
    this.isAdminNow = admin;
  }

  private isBusy(): boolean {
    return this.loading || this.actingKey.length > 0;
  }

  private canKeepResponse(seq: number, reqSession: AccountSession, reqItemId: number): boolean {
    if (!this.alive || this.itemId !== reqItemId || this.reqSeq !== seq) {
      return false;
    }
    if (!Store.I.isSessionCurrent(reqSession) || Store.I.me === undefined || !Store.I.isAdmin()) {
      this.syncIdentity();
      return false;
    }
    return true;
  }

  private hasActiveJobs(): boolean {
    for (let i: number = 0; i < this.jobs.length; i++) {
      if (lcJobIsActive(this.jobs[i])) {
        return true;
      }
    }
    return false;
  }

  private schedulePoll(): void {
    this.stopPoll();
    if (!this.isVisibleNow() || !this.isAdminNow || !this.canManage || !this.hasActiveJobs()) {
      return;
    }
    const reqMid: number = this.itemId;
    const reqSess: AccountSession = this.boundSession;
    this.pollTimer = setTimeout(() => {
      this.pollTimer = -1;
      if (!this.isVisibleNow() || this.itemId !== reqMid || !Store.I.isSessionCurrent(reqSess)) {
        return;
      }
      if (!this.isBusy()) {
        this.loadItem(true);
      } else {
        this.schedulePoll();
      }
    }, POLL_INTERVAL_MS);
  }

  private findSourceById(sid: number): LocalCopySource | null {
    if (sid <= 0) {
      return null;
    }
    for (let i: number = 0; i < this.sources.length; i++) {
      if (lcSourceId(this.sources[i]) === sid) {
        return this.sources[i];
      }
    }
    return null;
  }

  private selectedSourceTitle(): string {
    const s: LocalCopySource | null = this.findSourceById(this.selectedSourceId);
    return s !== null ? lcSourceDisplayTitle(s) : '';
  }

  private selectedSourceSizeText(): string {
    const s: LocalCopySource | null = this.findSourceById(this.selectedSourceId);
    if (s === null) {
      return '大小未知';
    }
    const sz: number = lcSourceSize(s);
    return sz > 0 ? sizeText(sz) : '大小未知';
  }

  private selectedSourceCloudText(): string {
    const s: LocalCopySource | null = this.findSourceById(this.selectedSourceId);
    return s !== null ? lcSourceCloudNotice(s) : '原片保留，不占用本机离线空间';
  }

  private reconcileSelection(): void {
    let pickedSrc: LocalCopySource | null = this.findSourceById(this.selectedSourceId);
    if (pickedSrc === null && this.initialSourceId > 0) {
      pickedSrc = this.findSourceById(this.initialSourceId);
    }
    if (pickedSrc === null && this.sources.length > 0) {
      pickedSrc = this.sources[0];
    }
    this.selectedSourceId = pickedSrc !== null ? lcSourceId(pickedSrc) : 0;

    let validTarget: boolean = false;
    for (let i: number = 0; i < this.targets.length; i++) {
      if (lcTargetKey(this.targets[i]) === this.selectedTargetKey && this.selectedTargetKey.length > 0) {
        validTarget = true;
        break;
      }
    }
    if (!validTarget) {
      this.selectedTargetKey = '';
      if (pickedSrc !== null && pickedSrc.target_keys !== undefined && pickedSrc.target_keys.length > 0) {
        for (let i: number = 0; i < this.targets.length; i++) {
          const tk: string = lcTargetKey(this.targets[i]);
          if (tk.length > 0 && pickedSrc.target_keys.indexOf(tk) >= 0) {
            this.selectedTargetKey = tk;
            break;
          }
        }
      }
      if (this.selectedTargetKey.length === 0 && this.targets.length > 0) {
        this.selectedTargetKey = lcTargetKey(this.targets[0]);
      }
    }
  }

  private async loadItem(silent: boolean): Promise<void> {
    this.syncIdentity();
    if (!this.alive || !this.isAdminNow || this.itemId <= 0) {
      return;
    }
    const base: string = lcServerBase();
    if (base.length === 0 || !Store.I.token || Store.I.token.length === 0) {
      this.errorText = '请先登录管理员账号并配置服务地址';
      return;
    }
    const seq: number = ++this.reqSeq;
    const reqSess: AccountSession = this.boundSession;
    const reqMid: number = this.itemId;
    if (!silent) {
      this.loading = true;
      this.errorText = '';
    }
    this.stopPoll();

    try {
      const raw: string = await httpGet(
        `${base}/api/v1/local-copies?item_id=${reqMid}`,
        Store.I.token,
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepResponse(seq, reqSess, reqMid)) {
        return;
      }
      const parsed: LocalCopyListResp | null = raw && raw.trim().length > 0 ? JSON.parse(raw) as LocalCopyListResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.legacyUnsupported = lcIsLegacyUnsupported(srvErr);
        this.errorText = lcFriendlyError(srvErr, '读取本地保存状态失败，请稍后重试');
        this.loading = false;
        return;
      }
      this.legacyUnsupported = false;
      this.canManage = parsed.can_manage === true;
      this.targets = parsed.targets !== undefined && Array.isArray(parsed.targets) ? parsed.targets : [];
      this.sources = parsed.sources !== undefined && Array.isArray(parsed.sources) ? parsed.sources : [];
      this.jobs = parsed.jobs !== undefined && Array.isArray(parsed.jobs)
        ? parsed.jobs
        : (parsed.items !== undefined && Array.isArray(parsed.items) ? parsed.items : []);
      this.reconcileSelection();
      this.lastLoadedAt = Math.floor(Date.now() / 1000);
      this.errorText = '';
      this.loading = false;
      this.schedulePoll();
    } catch (e) {
      if (!this.canKeepResponse(seq, reqSess, reqMid)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.legacyUnsupported = lcIsLegacyUnsupported(errMsg);
      if (!silent || this.lastLoadedAt === 0) {
        this.errorText = lcFriendlyError(errMsg, '读取本地保存状态失败，请稍后重试');
      }
      this.loading = false;
    }
  }

  private canSubmitSelected(): boolean {
    if (!this.canManage || this.isBusy() || this.targets.length === 0) {
      return false;
    }
    const src: LocalCopySource | null = this.findSourceById(this.selectedSourceId);
    if (src === null) {
      return false;
    }
    return lcItemSourceCanSave(src, this.selectedTargetKey, this.targets.length > 0);
  }

  private async submitSelectedCopy(): Promise<void> {
    this.syncIdentity();
    if (!this.canSubmitSelected()) {
      return;
    }
    const src: LocalCopySource | null = this.findSourceById(this.selectedSourceId);
    if (src === null) {
      return;
    }
    const sid: number = lcSourceId(src);
    const choice: string = lcSourceChoice(src);
    const targetKey: string = this.selectedTargetKey.trim();
    const base: string = lcServerBase();
    if (sid <= 0 || choice.length === 0 || targetKey.length === 0 || base.length === 0) {
      return;
    }

    const seq: number = ++this.reqSeq;
    const reqSess: AccountSession = this.boundSession;
    const reqMid: number = this.itemId;
    this.actingKey = `submit:${sid}`;
    this.errorText = '';
    this.noticeText = '';
    this.stopPoll();

    try {
      const payload: LocalCopySingleSubmitReq = {
        item_id: reqMid,
        source_id: sid,
        target_library_key: targetKey,
        choice: choice
      };
      const raw: string = await httpPost(
        `${base}/api/v1/local-copies`,
        Store.I.token,
        JSON.stringify(payload),
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepResponse(seq, reqSess, reqMid)) {
        return;
      }
      const parsed: LocalCopySingleSubmitResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopySingleSubmitResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.errorText = lcFriendlyError(srvErr, '提交保存失败，请刷新核对后再试');
        this.actingKey = '';
        return;
      }
      this.confirmSubmitOpen = false;
      this.actingKey = '';
      if (parsed.existing === true) {
        this.noticeText = '该版本在目标片库已有保存任务或副本记录，请查看下方状态';
      } else {
        this.noticeText = '已提交到服务器保存队列（已提交不等于已保存，可在下方查看进度）';
      }
      await this.loadItem(true);
    } catch (e) {
      if (!this.canKeepResponse(seq, reqSess, reqMid)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = lcFriendlyError(errMsg, '提交保存失败，请稍后重试');
      this.actingKey = '';
    }
  }

  private patchJob(updated: LocalCopyJob): void {
    const uid: string = lcJobId(updated);
    if (uid.length === 0) {
      return;
    }
    const next: LocalCopyJob[] = [];
    let replaced: boolean = false;
    for (let i: number = 0; i < this.jobs.length; i++) {
      if (lcJobId(this.jobs[i]) === uid) {
        next.push(lcMergeJob(this.jobs[i], updated));
        replaced = true;
      } else {
        next.push(this.jobs[i]);
      }
    }
    if (!replaced) {
      next.unshift(updated);
    }
    this.jobs = next;
  }

  private removeJobById(jid: string): void {
    const next: LocalCopyJob[] = [];
    for (let i: number = 0; i < this.jobs.length; i++) {
      if (lcJobId(this.jobs[i]) !== jid) {
        next.push(this.jobs[i]);
      }
    }
    this.jobs = next;
  }

  private async runJobAction(job: LocalCopyJob, action: string): Promise<void> {
    this.syncIdentity();
    if (!this.canManage || this.isBusy()) {
      return;
    }
    const jid: string = lcJobId(job);
    if (jid.length === 0) {
      return;
    }
    if (action === 'pause' && (job.can_pause !== true || job.pausing === true)) {
      return;
    }
    if (action === 'retry' && job.can_retry !== true) {
      return;
    }
    const base: string = lcServerBase();
    if (base.length === 0) {
      return;
    }

    const seq: number = ++this.reqSeq;
    const reqSess: AccountSession = this.boundSession;
    const reqMid: number = this.itemId;
    this.actingKey = `${action}:${jid}`;
    this.errorText = '';
    this.noticeText = '';
    this.stopPoll();

    try {
      const raw: string = await httpPost(
        `${base}/api/v1/local-copies/${encodeURIComponent(jid)}/${action}`,
        Store.I.token,
        '{}',
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepResponse(seq, reqSess, reqMid)) {
        return;
      }
      const parsed: LocalCopyJobActionResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyJobActionResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.errorText = lcFriendlyError(srvErr, action === 'pause' ? '暂停失败，请稍后重试' : '继续或重试失败，请稍后重试');
        this.actingKey = '';
        this.schedulePoll();
        return;
      }
      const updated: LocalCopyJob | null = lcExtractJob(parsed);
      if (updated !== null) {
        this.patchJob(updated);
        if (action === 'pause') {
          this.noticeText = updated.pausing === true ? '正在等待当前一小段写完' : '任务已暂停';
        } else {
          this.noticeText = lcJobResumeBytes(job) > 0 ? '已提交，将先核对断点' : '任务已加入队列';
        }
      } else {
        this.noticeText = action === 'pause' ? '已提交暂停请求' : '已提交核对与继续请求';
      }
      this.actingKey = '';
      this.schedulePoll();
    } catch (e) {
      if (!this.canKeepResponse(seq, reqSess, reqMid)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = lcFriendlyError(errMsg, '操作任务失败，请稍后重试');
      this.actingKey = '';
      this.schedulePoll();
    }
  }

  private async confirmDiscardJob(): Promise<void> {
    this.syncIdentity();
    const target: LocalCopyJob | null = this.pendingDiscardJob;
    if (!this.canManage || this.isBusy() || target === null || target.can_discard !== true) {
      this.pendingDiscardJob = null;
      return;
    }
    const jid: string = lcJobId(target);
    const base: string = lcServerBase();
    if (jid.length === 0 || base.length === 0) {
      this.pendingDiscardJob = null;
      return;
    }
    const seq: number = ++this.reqSeq;
    const reqSess: AccountSession = this.boundSession;
    const reqMid: number = this.itemId;
    this.actingKey = `discard:${jid}`;
    this.errorText = '';
    this.noticeText = '';
    this.stopPoll();

    try {
      const raw: string = await httpPost(
        `${base}/api/v1/local-copies/${encodeURIComponent(jid)}/discard`,
        Store.I.token,
        '{}',
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepResponse(seq, reqSess, reqMid)) {
        return;
      }
      const parsed: LocalCopyDiscardResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyDiscardResp : null;
      if (parsed === null || parsed.ok !== true) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.errorText = lcFriendlyError(srvErr, '丢弃暂存失败，请刷新核对后再试');
        this.actingKey = '';
        return;
      }
      this.pendingDiscardJob = null;
      this.expandedDangerJobId = '';
      this.removeJobById(jid);
      this.noticeText = '已永久清除该未完成任务及暂存文件，原片已保留';
      this.actingKey = '';
      await this.loadItem(true);
    } catch (e) {
      if (!this.canKeepResponse(seq, reqSess, reqMid)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = lcFriendlyError(errMsg, '丢弃暂存失败，请稍后重试');
      this.actingKey = '';
    }
  }

  private openAllTasks(): void {
    this.stopPoll();
    this.onClose();
    if (this.onOpenAll !== undefined) {
      this.onOpenAll();
      return;
    }
    try {
      router.pushUrl({ url: 'pages/LocalCopiesPage' });
    } catch (_e) {
      // ignore
    }
  }

  private itemDisplayHeader(): string {
    const num: string = this.itemNumber.trim();
    const t: string = this.itemTitle.trim();
    if (num.length > 0 && t.length > 0 && t !== num) {
      return `${num} · ${t}`;
    }
    return t.length > 0 ? t : (num.length > 0 ? num : `影片 #${this.itemId}`);
  }

  private pendingDiscardLabel(): string {
    const job: LocalCopyJob | null = this.pendingDiscardJob;
    if (job === null) {
      return '';
    }
    const src: string = lcJobSourceLabel(job);
    return src.length > 0 ? src : '未完成任务';
  }

  @Builder
  renderItemJobRow(job: LocalCopyJob, badge: LocalCopyBadge) {
    Column({ space: Theme.G_XS }) {
      Row({ space: Theme.G_XS }) {
        Text(lcJobSourceLabel(job).length > 0 ? lcJobSourceLabel(job) : '保存任务')
          .fontSize(Theme.T_META)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .maxLines(1)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)

        Text(badge.text)
          .fontSize(Theme.T_META)
          .fontColor(badge.color)
          .backgroundColor(badge.bg)
          .padding({ left: 7, right: 7, top: 2, bottom: 2 })
          .borderRadius(Theme.R_PILL)
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      if (lcJobTargetName(job, this.targets).length > 0) {
        Text(`目标片库：${lcJobTargetName(job, this.targets)}`)
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
      }

      if (lcJobStageHint(job).length > 0) {
        Text(lcJobStageHint(job))
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
      }

      if (lcJobTotalBytes(job) > 0 && (lcJobIsActive(job) || lcJobState(job) === 'paused')) {
        Column({ space: 4 }) {
          Row({ space: Theme.G_XS }) {
            Text(`${sizeText(lcJobCopiedBytes(job)) || '0 B'} / ${sizeText(lcJobTotalBytes(job))}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_FAINT)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
            Text(`${lcJobPercent(job)}%`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.ACCENT_INK)
          }
          .width('100%')

          Stack({ alignContent: Alignment.Start }) {
            Column()
              .width('100%')
              .height(4)
              .borderRadius(2)
              .backgroundColor(Theme.CARD_HI)
            Column()
              .width(`${lcJobPercent(job)}%`)
              .height(4)
              .borderRadius(2)
              .backgroundColor(Theme.ACCENT)
          }
          .width('100%')
        }
        .width('100%')
      } else if (lcJobTotalBytes(job) <= 0 && (lcJobIsActive(job) || lcJobState(job) === 'paused')) {
        Text(lcJobUnknownSizeText(job))
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }

      if (lcFormatRate(job.rate_bps).length > 0 || lcFormatEta(job.eta_seconds).length > 0) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          if (lcFormatRate(job.rate_bps).length > 0) {
            Text(`速度 ${lcFormatRate(job.rate_bps)}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
              .margin({ right: Theme.G_S })
          }
          if (lcFormatEta(job.eta_seconds).length > 0) {
            Text(`预计剩余 ${lcFormatEta(job.eta_seconds)}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
          }
        }
        .width('100%')
      }

      if (lcJobResumeBytes(job) > 0) {
        Text(`已保留 ${sizeText(lcJobResumeBytes(job))}，可以接着复制`)
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
      } else if (job.can_retry === true && lcJobState(job) === 'failed' && job.verify_only !== true) {
        Text('重试时将从头复制')
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }

      if (lcJobNote(job).length > 0) {
        Text(lcJobNote(job))
          .fontSize(Theme.T_META)
          .fontColor(lcJobState(job) === 'failed' ? Theme.DANGER : Theme.TEXT_DIM)
          .width('100%')
      }

      if (lcFormatTime(job.updated_at).length > 0) {
        Text(`更新于 ${lcFormatTime(job.updated_at)}`)
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }

      if (this.canManage && (job.can_pause === true || job.can_retry === true || job.can_discard === true)) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          if (job.can_pause === true && job.pausing !== true) {
            Text(this.actingKey === `pause:${lcJobId(job)}` ? '请求中…' : '暂停')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT)
              .backgroundColor(Theme.CARD_HI)
              .border({ width: 1, color: Theme.STROKE_HI })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ right: Theme.G_XS, top: 2 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                this.runJobAction(job, 'pause');
              })
          }

          if (job.can_retry === true) {
            Text(this.actingKey === `retry:${lcJobId(job)}` ? '提交中…' : lcContinueLabel(job))
              .fontSize(Theme.T_META)
              .fontColor(Theme.ACCENT_INK)
              .backgroundColor(Theme.ACCENT_SOFT)
              .border({ width: 1, color: Theme.accentAlpha(0.35) })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ right: Theme.G_XS, top: 2 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                this.runJobAction(job, 'retry');
              })
          }

          if (job.can_discard === true) {
            if (this.expandedDangerJobId === lcJobId(job)) {
              Text('丢弃暂存')
                .fontSize(Theme.T_META)
                .fontColor(Theme.DANGER)
                .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
                .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.35) })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                .margin({ right: Theme.G_XS, top: 2 })
                .opacity(this.isBusy() ? 0.5 : 1)
                .onClick(() => {
                  if (!this.isBusy()) {
                    this.pendingDiscardJob = job;
                  }
                })
              Text('收起')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_FAINT)
                .padding({ left: 6, right: 6, top: 5, bottom: 5 })
                .margin({ top: 2 })
                .onClick(() => {
                  this.expandedDangerJobId = '';
                })
            } else {
              Text('更多')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_DIM)
                .backgroundColor(Theme.CARD_HI)
                .border({ width: 1, color: Theme.STROKE })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                .margin({ top: 2 })
                .onClick(() => {
                  this.expandedDangerJobId = lcJobId(job);
                })
            }
          }
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding(Theme.G_S)
    .backgroundColor(Theme.CARD)
    .borderRadius(Theme.RADIUS)
    .border({ width: 1, color: Theme.STROKE })
  }

  build() {
    Column() {
      if (this.isAdminNow) {
        Column({ space: Theme.G_S }) {
          Row({ space: Theme.G_S }) {
            Column({ space: 2 }) {
              Row({ space: Theme.G_XS }) {
                Text('本地保存')
                  .fontSize(Theme.T_TITLE)
                  .fontWeight(FontWeight.Bold)
                  .fontColor(Theme.TEXT)
                Text('管理员')
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.ACCENT_INK)
                  .backgroundColor(Theme.ACCENT_SOFT)
                  .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                  .borderRadius(Theme.R_PILL)
              }
              .alignItems(VerticalAlign.Center)

              Text(this.itemDisplayHeader())
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_DIM)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
            }
            .alignItems(HorizontalAlign.Start)
            .layoutWeight(1)

            Text(this.loading ? '刷新中' : '刷新')
              .fontSize(Theme.T_META)
              .fontColor(Theme.ACCENT_INK)
              .backgroundColor(Theme.ACCENT_SOFT)
              .border({ width: 1, color: Theme.accentAlpha(0.35) })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 9, right: 9, top: 4, bottom: 4 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                if (!this.isBusy()) {
                  this.loadItem(false);
                }
              })

            Text('✕')
              .fontSize(Theme.T_BODY)
              .fontColor(Theme.TEXT_DIM)
              .width(30)
              .height(30)
              .textAlign(TextAlign.Center)
              .onClick(() => {
                this.onClose();
              })
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)

          Text('存到 AVera 所在电脑或 NAS 的片库（保留原片）；与「下载到此设备（离线）」不同，不会占用本机存储。')
            .fontSize(Theme.T_META)
            .fontColor(Theme.TEXT_FAINT)
            .width('100%')

          Row({ space: Theme.G_XS }) {
            Text('统一查看全部进度、暂停与历史记录')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
            Text('全部保存任务 ›')
              .fontSize(Theme.T_META)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .backgroundColor(Theme.ACCENT_SOFT)
              .border({ width: 1, color: Theme.accentAlpha(0.35) })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 4, bottom: 4 })
              .onClick(() => {
                this.openAllTasks();
              })
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)

          if (this.errorText.length > 0) {
            Text(this.errorText)
              .fontSize(Theme.T_META)
              .fontColor(Theme.DANGER)
              .width('100%')
              .padding(Theme.G_S)
              .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
              .borderRadius(Theme.RADIUS)
              .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.35) })
          }

          if (this.noticeText.length > 0) {
            Text(this.noticeText)
              .fontSize(Theme.T_META)
              .fontColor(Theme.ACCENT_INK)
              .width('100%')
              .padding(Theme.G_S)
              .backgroundColor(Theme.ACCENT_SOFT)
              .borderRadius(Theme.RADIUS)
              .border({ width: 1, color: Theme.accentAlpha(0.35) })
          }

          Scroll() {
            Column({ space: Theme.G_S }) {
              if (this.loading && this.lastLoadedAt === 0) {
                Column({ space: Theme.G_XS }) {
                  LoadingProgress()
                    .width(24)
                    .height(24)
                    .color(Theme.ACCENT)
                  Text('正在核对可保存版本与目标片库…')
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.TEXT_DIM)
                }
                .width('100%')
                .height(96)
                .justifyContent(FlexAlign.Center)
              } else if (this.legacyUnsupported) {
                Text('当前服务端暂不支持本地保存，原有下载与观看功能不受影响。')
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                  .padding(Theme.G_S)
                  .backgroundColor(Theme.CARD)
                  .borderRadius(Theme.RADIUS)
              } else {
                if (!this.canManage && this.lastLoadedAt > 0) {
                  Text('当前账号无本地保存管理权限，仅可查看状态。')
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.GOLD)
                    .width('100%')
                    .padding(Theme.G_S)
                    .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.14))
                    .borderRadius(Theme.RADIUS)
                    .border({ width: 1, color: Theme.alphaOf(Theme.GOLD, 0.32) })
                }

                Column({ space: Theme.G_XS }) {
                  Text('目标片库')
                    .fontSize(Theme.T_META)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')

                  if (this.targets.length === 0) {
                    Text('当前没有启用接收副本的本地片库。请前往「片源设置」启用接收副本，此处不会擅自更改目录。')
                      .fontSize(Theme.T_META)
                      .fontColor(Theme.GOLD)
                      .width('100%')
                      .padding(Theme.G_S)
                      .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.12))
                      .borderRadius(Theme.RADIUS)
                      .border({ width: 1, color: Theme.alphaOf(Theme.GOLD, 0.30) })
                  } else {
                    Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                      ForEach(
                        this.targets,
                        (t: LocalCopyTarget) => {
                          Column({ space: 2 }) {
                            Text(lcTargetName(t))
                              .fontSize(Theme.T_META)
                              .fontWeight(FontWeight.Medium)
                              .fontColor(lcTargetKey(t) === this.selectedTargetKey ? Theme.ACCENT_INK : Theme.TEXT)
                              .maxLines(1)
                            if (lcTargetFreeBytes(t) > 0) {
                              Text(`剩余 ${sizeText(lcTargetFreeBytes(t))}`)
                                .fontSize(10)
                                .fontColor(Theme.TEXT_FAINT)
                            }
                          }
                          .alignItems(HorizontalAlign.Start)
                          .padding({ left: 10, right: 10, top: 6, bottom: 6 })
                          .margin({ right: Theme.G_XS, bottom: Theme.G_XS })
                          .backgroundColor(lcTargetKey(t) === this.selectedTargetKey ? Theme.ACCENT_SOFT : Theme.CARD)
                          .border({
                            width: 1,
                            color: lcTargetKey(t) === this.selectedTargetKey ? Theme.accentAlpha(0.50) : Theme.STROKE
                          })
                          .borderRadius(Theme.RADIUS)
                          .onClick(() => {
                            const key: string = lcTargetKey(t);
                            if (key.length > 0 && !this.isBusy()) {
                              this.selectedTargetKey = key;
                              this.confirmSubmitOpen = false;
                            }
                          })
                        },
                        (t: LocalCopyTarget) => `tgt-${lcTargetKey(t)}-${lcTargetKey(t) === this.selectedTargetKey ? 1 : 0}-${this.themeEpoch}`
                      )
                    }
                    .width('100%')
                  }
                }
                .width('100%')

                Column({ space: Theme.G_XS }) {
                  Text(`版本与分段（共 ${this.sources.length} 份）`)
                    .fontSize(Theme.T_META)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT_DIM)
                    .width('100%')

                  if (this.initialSourceId > 0 && this.lastLoadedAt > 0 && this.findSourceById(this.initialSourceId) === null) {
                    Text('原选中的版本未在服务端可核对列表中找到，请从下方重新确认版本。')
                      .fontSize(Theme.T_META)
                      .fontColor(Theme.GOLD)
                      .width('100%')
                  }

                  if (this.sources.length === 0) {
                    Text('服务端未返回此片的可核对版本。')
                      .fontSize(Theme.T_META)
                      .fontColor(Theme.TEXT_FAINT)
                      .width('100%')
                      .padding(Theme.G_S)
                      .backgroundColor(Theme.CARD)
                      .borderRadius(Theme.RADIUS)
                  } else {
                    ForEach(
                      this.sources,
                      (src: LocalCopySource) => {
                        Column({ space: 4 }) {
                          Row({ space: Theme.G_XS }) {
                            Text(lcSourceDisplayTitle(src))
                              .fontSize(Theme.T_BODY)
                              .fontWeight(FontWeight.Medium)
                              .fontColor(lcSourceId(src) === this.selectedSourceId ? Theme.ACCENT_INK : Theme.TEXT)
                              .maxLines(1)
                              .textOverflow({ overflow: TextOverflow.Ellipsis })
                              .layoutWeight(1)

                            Text(lcItemSourceCanSave(src, this.selectedTargetKey, this.targets.length > 0) ? '可保存' : '不可保存')
                              .fontSize(Theme.T_META)
                              .fontColor(lcItemSourceCanSave(src, this.selectedTargetKey, this.targets.length > 0) ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                              .backgroundColor(lcItemSourceCanSave(src, this.selectedTargetKey, this.targets.length > 0) ? Theme.ACCENT_SOFT : Theme.CARD_HI)
                              .padding({ left: 7, right: 7, top: 2, bottom: 2 })
                              .borderRadius(Theme.R_PILL)
                          }
                          .width('100%')
                          .alignItems(VerticalAlign.Center)

                          if (lcSourceFilename(src).length > 0 && lcSourceFilename(src) !== lcSourceDisplayTitle(src)) {
                            Text(lcSourceFilename(src))
                              .fontSize(Theme.T_META)
                              .fontColor(Theme.TEXT_DIM)
                              .maxLines(1)
                              .textOverflow({ overflow: TextOverflow.Ellipsis })
                              .width('100%')
                          }

                          Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                            if (src.definition !== undefined && src.definition.trim().length > 0) {
                              Text(src.definition.trim())
                                .fontSize(10)
                                .fontColor(Theme.ACCENT_INK)
                                .backgroundColor(Theme.ACCENT_SOFT)
                                .padding({ left: 5, right: 5, top: 1, bottom: 1 })
                                .borderRadius(4)
                                .margin({ right: 6, bottom: 2 })
                            }
                            if (lcSourceLibraryName(src).length > 0) {
                              Text(lcSourceLibraryName(src))
                                .fontSize(10)
                                .fontColor(Theme.GOLD)
                                .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.14))
                                .padding({ left: 5, right: 5, top: 1, bottom: 1 })
                                .borderRadius(4)
                                .margin({ right: 6, bottom: 2 })
                            }
                            Text(lcSourceSize(src) > 0 ? sizeText(lcSourceSize(src)) : '大小未知')
                              .fontSize(10)
                              .fontColor(Theme.TEXT_FAINT)
                              .margin({ right: 6, bottom: 2 })
                            if (lcSourceId(src) === this.initialSourceId && this.initialSourceId > 0) {
                              Text('本次所选')
                                .fontSize(10)
                                .fontColor(Theme.ACCENT_INK)
                                .margin({ bottom: 2 })
                            }
                          }
                          .width('100%')

                          if (!lcItemSourceCanSave(src, this.selectedTargetKey, this.targets.length > 0)) {
                            Text(lcSourceBlockedReason(src, this.selectedTargetKey, this.targets))
                              .fontSize(Theme.T_META)
                              .fontColor(Theme.TEXT_FAINT)
                              .width('100%')
                          }
                        }
                        .width('100%')
                        .padding(Theme.G_S)
                        .backgroundColor(lcSourceId(src) === this.selectedSourceId ? Theme.CARD_HI : Theme.CARD)
                        .borderRadius(Theme.RADIUS)
                        .border({
                          width: 1,
                          color: lcSourceId(src) === this.selectedSourceId ? Theme.accentAlpha(0.55) : Theme.STROKE
                        })
                        .onClick(() => {
                          const sid: number = lcSourceId(src);
                          if (sid > 0 && !this.isBusy()) {
                            this.selectedSourceId = sid;
                            this.confirmSubmitOpen = false;
                            if (src.target_keys !== undefined && src.target_keys.length > 0 &&
                              src.target_keys.indexOf(this.selectedTargetKey) < 0) {
                              for (let i: number = 0; i < this.targets.length; i++) {
                                const tk: string = lcTargetKey(this.targets[i]);
                                if (src.target_keys.indexOf(tk) >= 0) {
                                  this.selectedTargetKey = tk;
                                  break;
                                }
                              }
                            }
                          }
                        })
                      },
                      (src: LocalCopySource) => `src-${lcSourceId(src)}-${lcSourceId(src) === this.selectedSourceId ? 1 : 0}-${this.selectedTargetKey}-${this.themeEpoch}`
                    )
                  }
                }
                .width('100%')

                if (this.selectedSourceId > 0) {
                  if (this.confirmSubmitOpen && this.canSubmitSelected()) {
                    Column({ space: Theme.G_XS }) {
                      Text('请核对保存信息后确认提交')
                        .fontSize(Theme.T_BODY)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.TEXT)
                        .width('100%')

                      Text(`版本：${this.selectedSourceTitle()}`)
                        .fontSize(Theme.T_META)
                        .fontColor(Theme.TEXT_DIM)
                        .width('100%')

                      Text(`目标片库：${lcFindTargetName(this.targets, this.selectedTargetKey)}`)
                        .fontSize(Theme.T_META)
                        .fontColor(Theme.TEXT_DIM)
                        .width('100%')

                      Text(`大小：${this.selectedSourceSizeText()}`)
                        .fontSize(Theme.T_META)
                        .fontColor(Theme.TEXT_DIM)
                        .width('100%')

                      Text(`提示：${this.selectedSourceCloudText()}`)
                        .fontSize(Theme.T_META)
                        .fontColor(Theme.GOLD)
                        .width('100%')

                      Row({ space: Theme.G_S }) {
                        Text('返回修改')
                          .fontSize(Theme.T_META)
                          .fontColor(Theme.TEXT_DIM)
                          .layoutWeight(1)
                          .textAlign(TextAlign.Center)
                          .padding({ top: 9, bottom: 9 })
                          .backgroundColor(Theme.CARD)
                          .border({ width: 1, color: Theme.STROKE })
                          .borderRadius(Theme.R_PILL)
                          .onClick(() => {
                            if (!this.isBusy()) {
                              this.confirmSubmitOpen = false;
                            }
                          })

                        Text(this.actingKey.indexOf('submit:') === 0 ? '提交中…' : '确认保存到片库')
                          .fontSize(Theme.T_META)
                          .fontWeight(FontWeight.Medium)
                          .fontColor(Theme.ON_ACCENT)
                          .layoutWeight(1)
                          .textAlign(TextAlign.Center)
                          .padding({ top: 9, bottom: 9 })
                          .linearGradient(Theme.ctaGradient())
                          .borderRadius(Theme.R_PILL)
                          .opacity(this.isBusy() ? 0.55 : 1)
                          .onClick(() => {
                            this.submitSelectedCopy();
                          })
                      }
                      .width('100%')
                      .padding({ top: 4 })
                    }
                    .width('100%')
                    .padding(Theme.G_S)
                    .backgroundColor(Theme.CARD_HI)
                    .borderRadius(Theme.RADIUS)
                    .border({ width: 1, color: Theme.accentAlpha(0.45) })
                  } else if (this.canSubmitSelected()) {
                    Column({ space: Theme.G_XS }) {
                      Text(this.selectedSourceCloudText())
                        .fontSize(Theme.T_META)
                        .fontColor(Theme.TEXT_FAINT)
                        .width('100%')

                      Text('下一步：核对并确认保存')
                        .fontSize(Theme.T_BODY)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.ON_ACCENT)
                        .width('100%')
                        .textAlign(TextAlign.Center)
                        .padding({ top: 10, bottom: 10 })
                        .linearGradient(Theme.ctaGradient())
                        .borderRadius(Theme.R_PILL)
                        .onClick(() => {
                          this.confirmSubmitOpen = true;
                        })
                    }
                    .width('100%')
                  }
                }

                if (this.pendingDiscardJob !== null) {
                  Column({ space: Theme.G_XS }) {
                    Text('确认永久丢弃此未完成任务与暂存文件？')
                      .fontSize(Theme.T_BODY)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.DANGER)
                      .width('100%')

                    Text(`任务：${this.pendingDiscardLabel()}`)
                      .fontSize(Theme.T_META)
                      .fontColor(Theme.TEXT_DIM)
                      .width('100%')

                    Text('将永久清除该未完成任务和它的暂存文件，不可恢复；原片完整保留不受影响。')
                      .fontSize(Theme.T_META)
                      .fontColor(Theme.TEXT_DIM)
                      .width('100%')

                    Row({ space: Theme.G_S }) {
                      Text('取消')
                        .fontSize(Theme.T_META)
                        .fontColor(Theme.TEXT_DIM)
                        .layoutWeight(1)
                        .textAlign(TextAlign.Center)
                        .padding({ top: 8, bottom: 8 })
                        .backgroundColor(Theme.CARD)
                        .border({ width: 1, color: Theme.STROKE })
                        .borderRadius(Theme.R_PILL)
                        .onClick(() => {
                          if (!this.isBusy()) {
                            this.pendingDiscardJob = null;
                          }
                        })

                      Text(this.actingKey.indexOf('discard:') === 0 ? '清除中…' : '确认永久清除')
                        .fontSize(Theme.T_META)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.DANGER)
                        .layoutWeight(1)
                        .textAlign(TextAlign.Center)
                        .padding({ top: 8, bottom: 8 })
                        .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.16))
                        .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.45) })
                        .borderRadius(Theme.R_PILL)
                        .opacity(this.isBusy() ? 0.5 : 1)
                        .onClick(() => {
                          this.confirmDiscardJob();
                        })
                    }
                    .width('100%')
                  }
                  .width('100%')
                  .padding(Theme.G_S)
                  .backgroundColor(Theme.CARD_HI)
                  .borderRadius(Theme.RADIUS)
                  .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.45) })
                }

                if (this.jobs.length > 0) {
                  Column({ space: Theme.G_XS }) {
                    Text(`本片保存任务（${this.jobs.length}）`)
                      .fontSize(Theme.T_META)
                      .fontWeight(FontWeight.Medium)
                      .fontColor(Theme.TEXT_DIM)
                      .width('100%')
                      .padding({ top: Theme.G_XS })

                    ForEach(
                      this.jobs,
                      (job: LocalCopyJob) => {
                        this.renderItemJobRow(job, lcJobStateBadge(job))
                      },
                      (job: LocalCopyJob, idx: number) => `ijob-${idx}-${lcJobId(job)}-${lcJobState(job)}-${job.pausing === true ? 1 : 0}-${lcJobCopiedBytes(job)}-${job.rate_bps ?? ''}-${job.eta_seconds ?? ''}-${this.expandedDangerJobId === lcJobId(job) ? 1 : 0}-${this.actingKey}-${this.themeEpoch}`
                    )
                  }
                  .width('100%')
                }
              }
            }
            .width('100%')
          }
          .scrollable(ScrollDirection.Vertical)
          .scrollBar(BarState.Off)
          .constraintSize({ maxHeight: 460 })
          .width('100%')
        }
        .width('100%')
        .padding({
          left: Theme.PAGE_PAD,
          right: Theme.PAGE_PAD,
          top: Theme.G_M,
          bottom: Theme.pageBottomSafe()
        })
        .backgroundColor(Theme.BG_RAISED)
        .borderRadius({ topLeft: 18, topRight: 18 })
        .border({ width: 1, color: Theme.STROKE })
        .onClick(() => {
        })
      }
    }
    .width('100%')
    .height('100%')
    .justifyContent(FlexAlign.End)
    .backgroundColor(Theme.alphaOf(Theme.BG, 0.68))
    .onClick(() => {
      if (!this.isBusy()) {
        this.onClose();
      }
    })
    .onVisibleAreaChange([0.0, 1.0], (isVisible: boolean, ratio: number) => {
      const nextVis: boolean = isVisible && ratio > 0;
      const becameVisible: boolean = nextVis && !this.areaVisible;
      this.areaVisible = nextVis;
      if (!this.areaVisible) {
        this.stopPoll();
      } else {
        this.syncIdentity();
        if (becameVisible && !this.isBusy()) {
          const nowSec: number = Math.floor(Date.now() / 1000);
          if (nowSec - this.lastLoadedAt >= RETURN_REFRESH_GAP_SEC) {
            this.loadItem(true);
            return;
          }
        }
        this.schedulePoll();
      }
    })
  }
}

/**
 * 独立可折叠的管理员「本地保存」全局管理与批量预检组件。
 * 设置页可在预热管理附近单行引用：LocalCopiesManageCard()
 * 可选入参：hostVisible（页面隐藏时停轮询、返回时自动刷新）、refreshTick（递增触发刷新）。
 */
@Component
export struct LocalCopiesManageCard {
  @Prop @Watch('onHostVisibleChange') hostVisible: boolean = true;
  @Prop @Watch('onHostRefreshChange') refreshTick: number = 0;
  @Prop standalone: boolean = false;
  onOpenDetail: ((itemId: number) => void) | undefined = undefined;

  @StorageProp('amaneThemeEpoch') themeEpoch: number = 0;
  @StorageProp('averaUserName') @Watch('syncIdentity') accountName: string = '';
  @StorageProp('averaIsAdmin') @Watch('syncIdentity') adminRole: boolean = false;

  @State isAdminNow: boolean = false;
  @State expanded: boolean = false;
  @State activeMode: string = 'jobs';
  @State canManage: boolean = false;
  @State legacyUnsupported: boolean = false;
  @State loadedOnce: boolean = false;
  @State targetsLoaded: boolean = false;
  @State loading: boolean = false;
  @State loadingMore: boolean = false;
  @State actingKey: string = '';
  @State errorText: string = '';
  @State noticeText: string = '';
  @State lastLoadedAt: number = 0;

  @State targets: LocalCopyTarget[] = [];
  @State jobs: LocalCopyJob[] = [];
  @State hasQueueSnapshot: boolean = false;
  @State queueCurrent: LocalCopyJob | null = null;
  @State queueWaiting: number = 0;
  @State queueNextTitles: string[] = [];
  @State queuePaused: number = 0;
  @State queueFailed: number = 0;
  @State bucket: string = 'recent';
  @State searchInput: string = '';
  @State appliedQuery: string = '';
  @State countAll: number = 0;
  @State countActive: number = 0;
  @State countAttention: number = 0;
  @State countReady: number = 0;
  @State hasMoreJobs: boolean = false;
  @State maxChoices: number = DEFAULT_MAX_CHOICES;
  @State batchSelectOpen: boolean = false;
  @State selectedJobIds: string[] = [];
  @State pendingControlAction: string = '';
  @State controlReceipt: ControlReceiptView | null = null;
  @State expandedDangerJobId: string = '';
  @State pendingDiscardJob: LocalCopyJob | null = null;

  @State batchTargetKey: string = '';
  @State batchQueryInput: string = '';
  @State batchAppliedQuery: string = '';
  @State batchActors: LocalCopyBatchActor[] = [];
  @State batchActor: LocalCopyBatchActor | null = null;
  @State batchItems: LocalCopyBatchItem[] = [];
  @State batchMatched: number = 0;
  @State batchTotal: number = 0;
  @State batchHasMore: boolean = false;
  @State batchLoading: boolean = false;
  @State batchLoadingMore: boolean = false;
  @State batchQueriedOnce: boolean = false;
  @State batchErrorText: string = '';
  @State batchSelections: BatchSelectionEntry[] = [];
  @State batchSkipStats: BatchSkipStats = lcEmptySkipStats();
  @State batchConfirmOpen: boolean = false;
  @State batchReceipt: BatchReceiptView | null = null;

  private alive: boolean = false;
  private areaVisible: boolean = true;
  private reqSeq: number = 0;
  private batchSeq: number = 0;
  private pollTimer: number = -1;
  private boundSession: AccountSession = Store.I.captureSession();

  aboutToAppear(): void {
    this.alive = true;
    this.expanded = this.standalone;
    this.syncIdentity();
    if (this.standalone && this.isAdminNow && !this.loadedOnce && !this.isBusy()) {
      this.loadJobs(0, false, false, false);
    }
  }

  aboutToDisappear(): void {
    this.alive = false;
    this.stopPoll();
    this.reqSeq += 1;
    this.batchSeq += 1;
  }

  private isVisibleNow(): boolean {
    // A tall standalone page may never meet the embedded card's visibility threshold.
    return this.alive && this.hostVisible && (this.standalone || (this.areaVisible && this.expanded));
  }

  private stopPoll(): void {
    if (this.pollTimer >= 0) {
      clearTimeout(this.pollTimer);
      this.pollTimer = -1;
    }
  }

  private onHostVisibleChange(): void {
    if (!this.alive) {
      return;
    }
    if (!this.hostVisible) {
      this.stopPoll();
      return;
    }
    this.syncIdentity();
    if (this.expanded && this.isAdminNow && !this.isBusy()) {
      this.refreshCurrentWorkflow();
    }
  }

  private onHostRefreshChange(): void {
    if (!this.alive || !this.expanded) {
      return;
    }
    this.syncIdentity();
    if (this.isAdminNow && !this.isBusy()) {
      this.refreshCurrentWorkflow();
    }
  }

  private refreshCurrentWorkflow(): void {
    if (this.activeMode === 'jobs') {
      this.loadJobs(0, false, true, true);
    } else if (!this.targetsLoaded || this.targets.length === 0) {
      this.loadBatchTargets();
    } else if (this.batchQueriedOnce) {
      this.queryBatch(0, false, true);
    }
  }

  private clearUserData(): void {
    this.stopPoll();
    this.reqSeq += 1;
    this.batchSeq += 1;
    this.expanded = this.standalone;
    this.activeMode = 'jobs';
    this.canManage = false;
    this.legacyUnsupported = false;
    this.loadedOnce = false;
    this.targetsLoaded = false;
    this.loading = false;
    this.loadingMore = false;
    this.actingKey = '';
    this.errorText = '';
    this.noticeText = '';
    this.lastLoadedAt = 0;
    this.targets = [];
    this.jobs = [];
    this.hasQueueSnapshot = false;
    this.queueCurrent = null;
    this.queueWaiting = 0;
    this.queueNextTitles = [];
    this.queuePaused = 0;
    this.queueFailed = 0;
    this.bucket = 'recent';
    this.searchInput = '';
    this.appliedQuery = '';
    this.countAll = 0;
    this.countActive = 0;
    this.countAttention = 0;
    this.countReady = 0;
    this.hasMoreJobs = false;
    this.maxChoices = DEFAULT_MAX_CHOICES;
    this.batchSelectOpen = false;
    this.selectedJobIds = [];
    this.pendingControlAction = '';
    this.controlReceipt = null;
    this.expandedDangerJobId = '';
    this.pendingDiscardJob = null;
    this.resetBatchState(true);
  }

  private resetBatchState(clearTarget: boolean): void {
    this.batchSeq += 1;
    if (clearTarget) {
      this.batchTargetKey = '';
    }
    this.batchQueryInput = '';
    this.batchAppliedQuery = '';
    this.batchActors = [];
    this.batchActor = null;
    this.batchItems = [];
    this.batchMatched = 0;
    this.batchTotal = 0;
    this.batchHasMore = false;
    this.batchLoading = false;
    this.batchLoadingMore = false;
    this.batchQueriedOnce = false;
    this.batchErrorText = '';
    this.batchSelections = [];
    this.batchSkipStats = lcEmptySkipStats();
    this.batchConfirmOpen = false;
    this.batchReceipt = null;
  }

  private syncIdentity(): void {
    if (!this.alive) {
      return;
    }
    const admin: boolean = Store.I.me !== undefined && Store.I.isAdmin();
    const sessionChanged: boolean = !Store.I.isSessionCurrent(this.boundSession);
    if (sessionChanged || !admin) {
      this.boundSession = Store.I.captureSession();
      this.clearUserData();
    }
    this.isAdminNow = admin;
    if (sessionChanged && admin && this.standalone && this.isVisibleNow() && !this.isBusy()) {
      this.loadJobs(0, false, false, false);
    }
  }

  private isBusy(): boolean {
    return this.loading || this.loadingMore || this.actingKey.length > 0 || this.batchLoading || this.batchLoadingMore;
  }

  private canKeepListResp(seq: number, reqSession: AccountSession): boolean {
    if (!this.alive || this.reqSeq !== seq) {
      return false;
    }
    if (!Store.I.isSessionCurrent(reqSession) || Store.I.me === undefined || !Store.I.isAdmin()) {
      this.syncIdentity();
      return false;
    }
    return true;
  }

  private canKeepBatchResp(seq: number, reqSession: AccountSession): boolean {
    if (!this.alive || this.batchSeq !== seq) {
      return false;
    }
    if (!Store.I.isSessionCurrent(reqSession) || Store.I.me === undefined || !Store.I.isAdmin()) {
      this.syncIdentity();
      return false;
    }
    return true;
  }

  private hasActiveJobs(): boolean {
    if (this.queueCurrent !== null || this.queueWaiting > 0) {
      return true;
    }
    if (this.countActive > 0) {
      return true;
    }
    for (let i: number = 0; i < this.jobs.length; i++) {
      if (lcJobIsActive(this.jobs[i])) {
        return true;
      }
    }
    return false;
  }

  private schedulePoll(): void {
    this.stopPoll();
    if (!this.isVisibleNow() || this.activeMode !== 'jobs' || !this.isAdminNow || !this.canManage ||
      (!this.hasActiveJobs() && !(this.standalone && this.hasQueueSnapshot))) {
      return;
    }
    const reqSess: AccountSession = this.boundSession;
    this.pollTimer = setTimeout(() => {
      this.pollTimer = -1;
      if (!this.isVisibleNow() || this.activeMode !== 'jobs' || !Store.I.isSessionCurrent(reqSess)) {
        return;
      }
      if (!this.isBusy()) {
        this.loadJobs(0, false, true, true, true);
      } else {
        this.schedulePoll();
      }
    }, this.queueCurrent !== null && this.queueCurrent.pausing === true ? 900 : this.queueCurrent !== null ? 2500 : this.hasActiveJobs() ? POLL_INTERVAL_MS : 12000);
  }

  private openItemDetail(itemId: number | undefined): void {
    if (itemId === undefined || itemId <= 0) {
      return;
    }
    if (this.onOpenDetail !== undefined) {
      this.onOpenDetail(itemId);
      return;
    }
    try {
      const params: DetailParams = { id: itemId };
      router.pushUrl({ url: 'pages/DetailPage', params: params });
    } catch (_e) {
      // ignore
    }
  }

  private applyQueueSnapshot(queue: LocalCopyQueueSnapshot | null | undefined): void {
    if (queue === undefined || queue === null) {
      this.hasQueueSnapshot = false;
      this.queueCurrent = null;
      this.queueWaiting = 0;
      this.queueNextTitles = [];
      this.queuePaused = 0;
      this.queueFailed = 0;
      return;
    }
    this.hasQueueSnapshot = true;
    const cur: LocalCopyJob | null = (queue.current !== undefined && queue.current !== null && lcIsQueueCurrentState(queue.current))
      ? queue.current : null;
    this.queueCurrent = cur;
    this.queueWaiting = queue.waiting !== undefined && queue.waiting > 0 ? queue.waiting : 0;
    this.queuePaused = queue.paused !== undefined && queue.paused > 0 ? queue.paused : 0;
    this.queueFailed = queue.failed !== undefined && queue.failed > 0 ? queue.failed : 0;
    const titles: string[] = [];
    if (queue.next_titles !== undefined && Array.isArray(queue.next_titles)) {
      for (let i: number = 0; i < queue.next_titles.length && titles.length < 3; i++) {
        const clean: string = lcSanitizeText(queue.next_titles[i], '');
        if (clean.length > 0) {
          titles.push(clean);
        }
      }
    }
    this.queueNextTitles = titles;
  }

  private isCurrentHeroJob(job: LocalCopyJob): boolean {
    if (!this.hasQueueSnapshot || this.queueCurrent === null) {
      return false;
    }
    const curId: string = lcJobId(this.queueCurrent);
    const jid: string = lcJobId(job);
    return curId.length > 0 && jid === curId;
  }

  private ensureDefaultBatchTarget(): void {
    if (this.targets.length === 0) {
      this.batchTargetKey = '';
      return;
    }
    for (let i: number = 0; i < this.targets.length; i++) {
      if (lcTargetKey(this.targets[i]) === this.batchTargetKey && this.batchTargetKey.length > 0) {
        return;
      }
    }
    this.batchTargetKey = lcTargetKey(this.targets[0]);
  }

  private applyCounts(counts: LocalCopyCounts | undefined, list: LocalCopyJob[]): void {
    if (counts !== undefined) {
      this.countAll = counts.all !== undefined && counts.all >= 0 ? counts.all : list.length;
      this.countActive = counts.active !== undefined && counts.active >= 0 ? counts.active : 0;
      this.countAttention = counts.attention !== undefined && counts.attention >= 0 ? counts.attention : 0;
      this.countReady = counts.ready !== undefined && counts.ready >= 0 ? counts.ready : 0;
      return;
    }
    let active: number = 0;
    let attention: number = 0;
    let ready: number = 0;
    for (let i: number = 0; i < list.length; i++) {
      const st: string = lcJobState(list[i]);
      if (lcJobIsActive(list[i])) {
        active += 1;
      } else if (st === 'paused' || st === 'failed') {
        attention += 1;
      } else if (st === 'ready') {
        ready += 1;
      }
    }
    this.countAll = list.length;
    this.countActive = active;
    this.countAttention = attention;
    this.countReady = ready;
  }

  private pruneSelectedJobIds(): void {
    if (this.expandedDangerJobId.length > 0) {
      let keepDanger: boolean = false;
      for (let i: number = 0; i < this.jobs.length; i++) {
        if (lcJobId(this.jobs[i]) === this.expandedDangerJobId && this.jobs[i].can_discard === true) {
          keepDanger = true;
          break;
        }
      }
      if (!keepDanger) {
        this.expandedDangerJobId = '';
      }
    }
    if (this.selectedJobIds.length === 0) {
      return;
    }
    const validIds: string[] = [];
    for (let i: number = 0; i < this.jobs.length; i++) {
      const jid: string = lcJobId(this.jobs[i]);
      if (jid.length > 0 && (this.jobs[i].can_pause === true || this.jobs[i].can_retry === true)) {
        validIds.push(jid);
      }
    }
    const next: string[] = [];
    for (let i: number = 0; i < this.selectedJobIds.length; i++) {
      if (validIds.indexOf(this.selectedJobIds[i]) >= 0) {
        next.push(this.selectedJobIds[i]);
      }
    }
    this.selectedJobIds = next;
  }

  private onToggleExpand(): void {
    if (this.standalone) {
      return;
    }
    this.syncIdentity();
    if (!this.isAdminNow) {
      return;
    }
    this.expanded = !this.expanded;
    if (!this.expanded) {
      this.stopPoll();
      this.pendingDiscardJob = null;
      this.expandedDangerJobId = '';
      this.pendingControlAction = '';
      this.batchConfirmOpen = false;
      return;
    }
    if (!this.loadedOnce && !this.isBusy()) {
      this.loadJobs(0, false, false, false);
    } else {
      this.schedulePoll();
    }
  }

  private buildJobsUrl(base: string, offset: number): string {
    let url: string = `${base}/api/v1/local-copies?bucket=${encodeURIComponent(this.bucket)}&offset=${offset}`;
    if (this.appliedQuery.length > 0) {
      url = `${url}&q=${encodeURIComponent(this.appliedQuery)}`;
    }
    return url;
  }

  private appendUniqueJobs(target: LocalCopyJob[], existingIds: string[], incoming: LocalCopyJob[]): void {
    for (let i: number = 0; i < incoming.length; i++) {
      const id: string = lcJobId(incoming[i]);
      if (id.length === 0 || existingIds.indexOf(id) < 0) {
        target.push(incoming[i]);
        existingIds.push(id);
      }
    }
  }

  private async loadJobs(offset: number, append: boolean, silent: boolean, preservePages: boolean = false, poll: boolean = false): Promise<void> {
    this.syncIdentity();
    if (!this.alive || !this.isAdminNow) {
      return;
    }
    const base: string = lcServerBase();
    if (base.length === 0 || !Store.I.token || Store.I.token.length === 0) {
      this.errorText = '请先登录管理员账号并配置服务地址';
      return;
    }
    const seq: number = ++this.reqSeq;
    const reqSess: AccountSession = this.boundSession;
    const safeOffset: number = offset > 0 ? offset : 0;
    const prevJobsSnapshot: LocalCopyJob[] = (!append && preservePages) ? this.jobs.slice() : [];
    const prevCount: number = prevJobsSnapshot.length;
    if (append) {
      this.loadingMore = true;
    } else if (!silent) {
      this.loading = true;
      this.errorText = '';
    }
    this.stopPoll();

    try {
      const raw: string = await httpGet(this.buildJobsUrl(base, safeOffset), Store.I.token, REQ_TIMEOUT_MS);
      if (!this.canKeepListResp(seq, reqSess)) {
        return;
      }
      const parsed: LocalCopyListResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyListResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.legacyUnsupported = lcIsLegacyUnsupported(srvErr);
        this.errorText = lcFriendlyError(srvErr, '获取本地保存任务失败，请稍后重试');
        this.loading = false;
        this.loadingMore = false;
        return;
      }
      this.legacyUnsupported = false;
      this.canManage = parsed.can_manage === true;
      if (parsed.targets !== undefined && Array.isArray(parsed.targets)) {
        this.targets = parsed.targets;
        this.targetsLoaded = true;
        this.ensureDefaultBatchTarget();
      }
      if (parsed.max_choices !== undefined && parsed.max_choices > 0) {
        this.maxChoices = parsed.max_choices;
      }
      if (safeOffset === 0) {
        this.applyQueueSnapshot(parsed.queue);
      }
      const incoming: LocalCopyJob[] = parsed.jobs !== undefined && Array.isArray(parsed.jobs)
        ? parsed.jobs
        : (parsed.items !== undefined && Array.isArray(parsed.items) ? parsed.items : []);
      let nextHasMore: boolean = parsed.has_more === true;
      if (append) {
        const merged: LocalCopyJob[] = this.jobs.slice();
        const existingIds: string[] = [];
        for (let i: number = 0; i < merged.length; i++) {
          existingIds.push(lcJobId(merged[i]));
        }
        this.appendUniqueJobs(merged, existingIds, incoming);
        this.jobs = merged;
      } else if (poll && nextHasMore && prevCount > incoming.length && parsed.counts !== undefined &&
        parsed.counts.all === this.countAll && parsed.counts.active === this.countActive &&
        parsed.counts.attention === this.countAttention && parsed.counts.ready === this.countReady &&
        incoming.every((job: LocalCopyJob, index: number) => lcJobId(job) === lcJobId(prevJobsSnapshot[index]) &&
          lcJobState(job) === lcJobState(prevJobsSnapshot[index]))) {
        // The worker only advances the first job. While just the byte count changes,
        // keep already loaded pages and selections without re-fetching the entire history.
        this.jobs = incoming.concat(prevJobsSnapshot.slice(incoming.length));
        nextHasMore = this.hasMoreJobs;
      } else if (preservePages && prevCount > incoming.length && nextHasMore) {
        const accumulated: LocalCopyJob[] = [];
        const seenIds: string[] = [];
        this.appendUniqueJobs(accumulated, seenIds, incoming);
        let extraPages: number = 0;
        let tailFailed: boolean = false;
        while (nextHasMore && accumulated.length < prevCount && extraPages < 20) {
          extraPages += 1;
          try {
            const extraRaw: string = await httpGet(this.buildJobsUrl(base, accumulated.length), Store.I.token, REQ_TIMEOUT_MS);
            if (!this.canKeepListResp(seq, reqSess)) {
              return;
            }
            const extraParsed: LocalCopyListResp | null = extraRaw && extraRaw.trim().length > 0
              ? JSON.parse(extraRaw) as LocalCopyListResp : null;
            if (extraParsed === null || extraParsed.ok === false) {
              tailFailed = true;
              break;
            }
            const moreItems: LocalCopyJob[] = extraParsed.jobs !== undefined && Array.isArray(extraParsed.jobs)
              ? extraParsed.jobs
              : (extraParsed.items !== undefined && Array.isArray(extraParsed.items) ? extraParsed.items : []);
            const beforeLen: number = accumulated.length;
            this.appendUniqueJobs(accumulated, seenIds, moreItems);
            nextHasMore = extraParsed.has_more === true;
            if (moreItems.length === 0 || accumulated.length === beforeLen) {
              break;
            }
          } catch (_tailErr) {
            if (!this.canKeepListResp(seq, reqSess)) {
              return;
            }
            tailFailed = true;
            break;
          }
        }
        if ((tailFailed || nextHasMore) && prevJobsSnapshot.length > accumulated.length) {
          this.appendUniqueJobs(accumulated, seenIds, prevJobsSnapshot);
        }
        this.jobs = accumulated;
      } else {
        this.jobs = incoming;
      }
      if (this.noticeText === '正在等待当前一小段写完' && (this.queueCurrent === null || !this.queueCurrent.pausing)) {
        this.noticeText = '';
      }
      this.applyCounts(parsed.counts, this.jobs);
      this.hasMoreJobs = nextHasMore;
      this.pruneSelectedJobIds();
      this.loadedOnce = true;
      this.lastLoadedAt = Math.floor(Date.now() / 1000);
      this.errorText = '';
      this.loading = false;
      this.loadingMore = false;
      this.schedulePoll();
    } catch (e) {
      if (!this.canKeepListResp(seq, reqSess)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.legacyUnsupported = lcIsLegacyUnsupported(errMsg);
      if (!silent || !this.loadedOnce) {
        this.errorText = lcFriendlyError(errMsg, '获取本地保存任务失败，请稍后重试');
      }
      this.loading = false;
      this.loadingMore = false;
      if (silent && this.loadedOnce && !this.legacyUnsupported) {
        this.errorText = '进度暂未刷新，连接恢复后会自动更新';
        this.schedulePoll();
      }
    }
  }

  private switchBucket(nextBucket: string): void {
    if (this.isBusy() || this.bucket === nextBucket) {
      return;
    }
    this.bucket = nextBucket;
    this.batchSelectOpen = false;
    this.selectedJobIds = [];
    this.pendingControlAction = '';
    this.controlReceipt = null;
    this.expandedDangerJobId = '';
    this.pendingDiscardJob = null;
    this.loadJobs(0, false, false, false);
  }

  private applyJobSearch(): void {
    if (this.isBusy()) {
      return;
    }
    this.appliedQuery = this.searchInput.trim();
    this.batchSelectOpen = false;
    this.selectedJobIds = [];
    this.pendingControlAction = '';
    this.controlReceipt = null;
    this.expandedDangerJobId = '';
    this.pendingDiscardJob = null;
    this.loadJobs(0, false, false, false);
  }

  private clearJobSearch(): void {
    if (this.isBusy()) {
      return;
    }
    this.searchInput = '';
    if (this.appliedQuery.length > 0) {
      this.appliedQuery = '';
      this.batchSelectOpen = false;
      this.selectedJobIds = [];
      this.pendingControlAction = '';
      this.expandedDangerJobId = '';
      this.loadJobs(0, false, false, false);
    }
  }

  private isJobSelected(jid: string): boolean {
    return jid.length > 0 && this.selectedJobIds.indexOf(jid) >= 0;
  }

  private toggleSelectJob(job: LocalCopyJob): void {
    if (!this.canManage || this.isBusy()) {
      return;
    }
    const jid: string = lcJobId(job);
    if (jid.length === 0) {
      return;
    }
    if (job.can_pause !== true && job.can_retry !== true) {
      return;
    }
    const next: string[] = this.selectedJobIds.slice();
    const idx: number = next.indexOf(jid);
    if (idx >= 0) {
      next.splice(idx, 1);
    } else {
      if (next.length >= this.maxChoices) {
        this.noticeText = `单次批量控制最多选择 ${this.maxChoices} 项`;
        return;
      }
      next.push(jid);
    }
    this.selectedJobIds = next;
    this.pendingControlAction = '';
  }

  private selectLoadedJobsFor(action: string): void {
    if (!this.canManage || this.isBusy()) {
      return;
    }
    const next: string[] = [];
    for (let i: number = 0; i < this.jobs.length; i++) {
      if (next.length >= this.maxChoices) {
        break;
      }
      const j: LocalCopyJob = this.jobs[i];
      const jid: string = lcJobId(j);
      if (jid.length === 0) {
        continue;
      }
      if (action === 'pause' && j.can_pause === true && j.pausing !== true) {
        next.push(jid);
      } else if (action === 'retry' && j.can_retry === true) {
        next.push(jid);
      }
    }
    this.selectedJobIds = next;
    this.pendingControlAction = '';
    this.controlReceipt = null;
  }

  private selectedIdsForAction(action: string): string[] {
    const out: string[] = [];
    for (let i: number = 0; i < this.jobs.length; i++) {
      const j: LocalCopyJob = this.jobs[i];
      const jid: string = lcJobId(j);
      if (jid.length === 0 || this.selectedJobIds.indexOf(jid) < 0) {
        continue;
      }
      if (action === 'pause' && j.can_pause === true && j.pausing !== true) {
        out.push(jid);
      } else if (action === 'retry' && j.can_retry === true) {
        out.push(jid);
      }
    }
    return out;
  }

  private loadedActionableCount(action: string): number {
    let count: number = 0;
    for (let i: number = 0; i < this.jobs.length; i++) {
      const j: LocalCopyJob = this.jobs[i];
      if (action === 'pause' && j.can_pause === true && j.pausing !== true) {
        count += 1;
      } else if (action === 'retry' && j.can_retry === true) {
        count += 1;
      }
    }
    return count;
  }

  private resolveJobLabelFromList(jobId: string | undefined): string {
    const jid: string = jobId !== undefined ? jobId.trim() : '';
    if (jid.length > 0) {
      for (let i: number = 0; i < this.jobs.length; i++) {
        if (lcJobId(this.jobs[i]) === jid) {
          const src: string = lcJobSourceLabel(this.jobs[i]);
          return src.length > 0 ? `${lcJobTitle(this.jobs[i])} · ${src}` : lcJobTitle(this.jobs[i]);
        }
      }
    }
    return '所选任务';
  }

  private async runBatchControl(action: string): Promise<void> {
    this.syncIdentity();
    if (!this.canManage || this.isBusy()) {
      return;
    }
    if (action !== 'pause' && action !== 'retry') {
      return;
    }
    const ids: string[] = this.selectedIdsForAction(action);
    if (ids.length === 0) {
      this.pendingControlAction = '';
      return;
    }
    const capped: string[] = ids.length > this.maxChoices ? ids.slice(0, this.maxChoices) : ids;
    const base: string = lcServerBase();
    if (base.length === 0) {
      return;
    }

    const seq: number = ++this.reqSeq;
    const reqSess: AccountSession = this.boundSession;
    this.actingKey = `control:${action}`;
    this.errorText = '';
    this.noticeText = '';
    this.controlReceipt = null;
    this.stopPoll();

    try {
      const payload: LocalCopyControlReq = { action: action, job_ids: capped };
      const raw: string = await httpPost(
        `${base}/api/v1/local-copies/control`,
        Store.I.token,
        JSON.stringify(payload),
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepListResp(seq, reqSess)) {
        return;
      }
      const parsed: LocalCopyControlResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyControlResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.errorText = lcFriendlyError(srvErr, '批量控制失败，请刷新核对后再试');
        this.actingKey = '';
        this.schedulePoll();
        return;
      }
      const accepted: string[] = parsed.accepted !== undefined && Array.isArray(parsed.accepted) ? parsed.accepted : [];
      const rawRej: LocalCopyControlReject[] = parsed.rejected !== undefined && Array.isArray(parsed.rejected)
        ? parsed.rejected : [];
      const resolvedRej: ResolvedRejectLine[] = [];
      for (let i: number = 0; i < rawRej.length; i++) {
        const line: ResolvedRejectLine = {
          key: `crej-${i}-${rawRej[i].job_id ?? ''}`,
          label: this.resolveJobLabelFromList(rawRej[i].job_id),
          reason: lcSanitizeText(rawRej[i].message, '当前状态不可执行此操作')
        };
        resolvedRej.push(line);
      }
      const rec: ControlReceiptView = {
        action: action,
        acceptedCount: accepted.length,
        rejected: resolvedRej
      };
      this.controlReceipt = rec;
      this.pendingControlAction = '';
      this.selectedJobIds = [];
      this.batchSelectOpen = false;
      this.actingKey = '';
      await this.loadJobs(0, false, true, true);
    } catch (e) {
      if (!this.canKeepListResp(seq, reqSess)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = lcFriendlyError(errMsg, '批量控制失败，请稍后重试');
      this.actingKey = '';
      this.schedulePoll();
    }
  }

  private patchJob(updated: LocalCopyJob): void {
    const uid: string = lcJobId(updated);
    if (uid.length === 0) {
      return;
    }
    if (this.queueCurrent !== null && lcJobId(this.queueCurrent) === uid) {
      const mergedCur: LocalCopyJob = lcMergeJob(this.queueCurrent, updated);
      this.queueCurrent = lcIsQueueCurrentState(mergedCur) ? mergedCur : null;
    }
    const next: LocalCopyJob[] = [];
    for (let i: number = 0; i < this.jobs.length; i++) {
      if (lcJobId(this.jobs[i]) === uid) {
        next.push(lcMergeJob(this.jobs[i], updated));
      } else {
        next.push(this.jobs[i]);
      }
    }
    this.jobs = next;
  }

  private async runSingleJobAction(job: LocalCopyJob, action: string): Promise<void> {
    this.syncIdentity();
    if (!this.canManage || this.isBusy()) {
      return;
    }
    const jid: string = lcJobId(job);
    if (jid.length === 0) {
      return;
    }
    if (action === 'pause' && (job.can_pause !== true || job.pausing === true)) {
      return;
    }
    if (action === 'retry' && job.can_retry !== true) {
      return;
    }
    const base: string = lcServerBase();
    if (base.length === 0) {
      return;
    }

    const seq: number = ++this.reqSeq;
    const reqSess: AccountSession = this.boundSession;
    this.actingKey = `job:${action}:${jid}`;
    this.errorText = '';
    this.noticeText = '';
    this.stopPoll();

    try {
      const raw: string = await httpPost(
        `${base}/api/v1/local-copies/${encodeURIComponent(jid)}/${action}`,
        Store.I.token,
        '{}',
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepListResp(seq, reqSess)) {
        return;
      }
      const parsed: LocalCopyJobActionResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyJobActionResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.errorText = lcFriendlyError(srvErr, action === 'pause' ? '暂停失败，请稍后重试' : '继续或重试失败，请稍后重试');
        this.actingKey = '';
        this.schedulePoll();
        return;
      }
      const updated: LocalCopyJob | null = lcExtractJob(parsed);
      if (updated !== null) {
        this.patchJob(updated);
        if (action === 'pause') {
          this.noticeText = updated.pausing === true ? '正在等待当前一小段写完' : '任务已暂停';
        } else {
          this.noticeText = lcJobResumeBytes(job) > 0 ? '已提交，将先核对断点' : '任务已加入队列';
        }
      }
      this.actingKey = '';
      await this.loadJobs(0, false, true, true);
    } catch (e) {
      if (!this.canKeepListResp(seq, reqSess)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = lcFriendlyError(errMsg, '操作任务失败，请稍后重试');
      this.actingKey = '';
      this.schedulePoll();
    }
  }

  private async confirmDiscardJob(): Promise<void> {
    this.syncIdentity();
    const target: LocalCopyJob | null = this.pendingDiscardJob;
    if (!this.canManage || this.isBusy() || target === null || target.can_discard !== true) {
      this.pendingDiscardJob = null;
      return;
    }
    const jid: string = lcJobId(target);
    const base: string = lcServerBase();
    if (jid.length === 0 || base.length === 0) {
      this.pendingDiscardJob = null;
      return;
    }

    const seq: number = ++this.reqSeq;
    const reqSess: AccountSession = this.boundSession;
    this.actingKey = `discard:${jid}`;
    this.errorText = '';
    this.noticeText = '';
    this.stopPoll();

    try {
      const raw: string = await httpPost(
        `${base}/api/v1/local-copies/${encodeURIComponent(jid)}/discard`,
        Store.I.token,
        '{}',
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepListResp(seq, reqSess)) {
        return;
      }
      const parsed: LocalCopyDiscardResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyDiscardResp : null;
      if (parsed === null || parsed.ok !== true) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.errorText = lcFriendlyError(srvErr, '丢弃暂存失败，请刷新核对后再试');
        this.actingKey = '';
        this.schedulePoll();
        return;
      }
      this.pendingDiscardJob = null;
      this.expandedDangerJobId = '';
      this.actingKey = '';
      this.noticeText = '已永久清除此未完成任务及暂存文件，原片完整保留';
      await this.loadJobs(0, false, true, true);
    } catch (e) {
      if (!this.canKeepListResp(seq, reqSess)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.errorText = lcFriendlyError(errMsg, '丢弃暂存失败，请稍后重试');
      this.actingKey = '';
      this.schedulePoll();
    }
  }

  // ─────────────────────────────── 批量预检（按演员或作品）

  private switchMode(mode: string): void {
    if (this.activeMode === mode) {
      return;
    }
    this.activeMode = mode;
    this.pendingDiscardJob = null;
    this.pendingControlAction = '';
    this.batchConfirmOpen = false;
    if (mode === 'jobs') {
      this.loadJobs(0, false, true, true);
    } else {
      this.stopPoll();
      this.ensureDefaultBatchTarget();
      if (!this.targetsLoaded && this.canManage && !this.isBusy()) {
        this.loadBatchTargets();
      }
    }
  }

  private async loadBatchTargets(): Promise<void> {
    this.syncIdentity();
    if (!this.alive || !this.isAdminNow || !this.canManage) {
      return;
    }
    const base: string = lcServerBase();
    if (base.length === 0 || !Store.I.token || Store.I.token.length === 0) {
      return;
    }
    const seq: number = ++this.batchSeq;
    const reqSess: AccountSession = this.boundSession;
    this.batchLoading = true;
    this.batchErrorText = '';
    try {
      const raw: string = await httpGet(`${base}/api/v1/local-copies/batch?offset=0`, Store.I.token, REQ_TIMEOUT_MS);
      if (!this.canKeepBatchResp(seq, reqSess)) {
        return;
      }
      const parsed: LocalCopyBatchQueryResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyBatchQueryResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.batchErrorText = lcFriendlyError(srvErr, '读取可选目标片库失败，请稍后重试');
        this.batchLoading = false;
        return;
      }
      if (parsed.can_manage === false) {
        this.canManage = false;
      }
      if (parsed.targets !== undefined && Array.isArray(parsed.targets)) {
        this.targets = parsed.targets;
        this.targetsLoaded = true;
        this.ensureDefaultBatchTarget();
      } else {
        this.targetsLoaded = true;
      }
      if (parsed.max_choices !== undefined && parsed.max_choices > 0) {
        this.maxChoices = parsed.max_choices;
      }
      this.batchLoading = false;
    } catch (e) {
      if (!this.canKeepBatchResp(seq, reqSess)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.batchErrorText = lcFriendlyError(errMsg, '读取可选目标片库失败，请稍后重试');
      this.batchLoading = false;
    }
  }

  private selectBatchTarget(key: string): void {
    if (this.isBusy() || key.length === 0 || this.batchTargetKey === key) {
      return;
    }
    this.batchTargetKey = key;
    this.batchSelections = [];
    this.batchSkipStats = lcEmptySkipStats();
    this.batchConfirmOpen = false;
    this.batchReceipt = null;
    if (this.batchActor !== null || this.batchAppliedQuery.length > 0) {
      this.queryBatch(0, false);
    }
  }

  private buildBatchUrl(base: string, actorId: number, q: string, offset: number): string {
    let url: string = `${base}/api/v1/local-copies/batch?target_library_key=${encodeURIComponent(this.batchTargetKey)}&offset=${offset}`;
    if (actorId > 0) {
      url = `${url}&actor_id=${actorId}`;
    } else {
      url = `${url}&q=${encodeURIComponent(q)}`;
    }
    return url;
  }

  private appendUniqueBatchItems(target: LocalCopyBatchItem[], existingIds: number[], incoming: LocalCopyBatchItem[]): void {
    for (let i: number = 0; i < incoming.length; i++) {
      const mid: number = lcBatchItemId(incoming[i]);
      if (mid <= 0 || existingIds.indexOf(mid) < 0) {
        target.push(incoming[i]);
        existingIds.push(mid);
      }
    }
  }

  private reconcileBatchSelections(prevSelections: BatchSelectionEntry[]): void {
    if (prevSelections.length === 0) {
      return;
    }
    const kept: BatchSelectionEntry[] = [];
    for (let i: number = 0; i < prevSelections.length; i++) {
      const prev: BatchSelectionEntry = prevSelections[i];
      if (prev.targetKey !== this.batchTargetKey) {
        continue;
      }
      let matched: BatchSelectionEntry | null = null;
      for (let j: number = 0; j < this.batchItems.length; j++) {
        const item: LocalCopyBatchItem = this.batchItems[j];
        const srcs: LocalCopySource[] = lcBatchItemSources(item);
        for (let k: number = 0; k < srcs.length; k++) {
          const s: LocalCopySource = srcs[k];
          if (lcSourceId(s) === prev.sourceId && lcBatchSourceCanSave(s, this.batchTargetKey, this.targets.length > 0)) {
            matched = {
              itemId: lcBatchItemId(item),
              itemLabel: lcBatchItemLabel(item),
              sourceId: prev.sourceId,
              sourceLabel: lcSourceDisplayTitle(s),
              targetKey: this.batchTargetKey,
              choice: lcSourceChoice(s),
              sizeBytes: lcSourceSize(s)
            };
            break;
          }
        }
        if (matched !== null) {
          break;
        }
      }
      if (matched !== null) {
        kept.push(matched);
      }
    }
    this.batchSelections = kept;
  }

  private async queryBatch(offset: number, append: boolean, preserveState: boolean = false): Promise<void> {
    this.syncIdentity();
    if (!this.alive || !this.isAdminNow || !this.canManage) {
      return;
    }
    if (this.targets.length === 0 || this.batchTargetKey.trim().length === 0) {
      this.batchErrorText = '请先选择目标片库后再预检';
      return;
    }
    const actorId: number = this.batchActor !== null && this.batchActor.id !== undefined ? this.batchActor.id : 0;
    const q: string = this.batchAppliedQuery.trim();
    if (actorId <= 0 && q.length === 0) {
      this.batchErrorText = '请输入演员名、片名或番号后再预检';
      return;
    }
    const base: string = lcServerBase();
    if (base.length === 0) {
      return;
    }

    const seq: number = ++this.batchSeq;
    const reqSess: AccountSession = this.boundSession;
    const safeOffset: number = offset > 0 ? offset : 0;
    const prevItemsSnap: LocalCopyBatchItem[] = (!append && preserveState) ? this.batchItems.slice() : [];
    const prevCount: number = prevItemsSnap.length;
    const prevSelectionsSnap: BatchSelectionEntry[] = (!append && preserveState) ? this.batchSelections.slice() : [];
    if (append) {
      this.batchLoadingMore = true;
    } else {
      this.batchLoading = true;
      this.batchErrorText = '';
      if (!preserveState) {
        this.batchSelections = [];
        this.batchSkipStats = lcEmptySkipStats();
        this.batchConfirmOpen = false;
        this.batchReceipt = null;
      }
    }

    try {
      const raw: string = await httpGet(this.buildBatchUrl(base, actorId, q, safeOffset), Store.I.token, REQ_TIMEOUT_MS);
      if (!this.canKeepBatchResp(seq, reqSess)) {
        return;
      }
      const parsed: LocalCopyBatchQueryResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyBatchQueryResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.batchErrorText = lcFriendlyError(srvErr, '批量预检失败，请稍后重试');
        this.batchLoading = false;
        this.batchLoadingMore = false;
        return;
      }
      if (parsed.can_manage === false) {
        this.canManage = false;
        this.batchLoading = false;
        this.batchLoadingMore = false;
        return;
      }
      if (parsed.targets !== undefined && Array.isArray(parsed.targets)) {
        this.targets = parsed.targets;
        this.targetsLoaded = true;
        this.ensureDefaultBatchTarget();
      }
      if (parsed.max_choices !== undefined && parsed.max_choices > 0) {
        this.maxChoices = parsed.max_choices;
      }
      if (parsed.actors !== undefined && Array.isArray(parsed.actors)) {
        this.batchActors = parsed.actors;
      } else if (!append) {
        this.batchActors = [];
      }
      if (parsed.actor !== undefined && parsed.actor !== null) {
        this.batchActor = parsed.actor;
      }
      const incoming: LocalCopyBatchItem[] = parsed.items !== undefined && Array.isArray(parsed.items)
        ? parsed.items : [];
      let nextHasMore: boolean = parsed.has_more === true;
      if (append) {
        const merged: LocalCopyBatchItem[] = this.batchItems.slice();
        const existingItemIds: number[] = [];
        for (let i: number = 0; i < merged.length; i++) {
          existingItemIds.push(lcBatchItemId(merged[i]));
        }
        this.appendUniqueBatchItems(merged, existingItemIds, incoming);
        this.batchItems = merged;
      } else if (preserveState && prevCount > incoming.length && nextHasMore) {
        const accumulated: LocalCopyBatchItem[] = [];
        const seenIds: number[] = [];
        this.appendUniqueBatchItems(accumulated, seenIds, incoming);
        let extraPages: number = 0;
        let tailFailed: boolean = false;
        while (nextHasMore && accumulated.length < prevCount && extraPages < 20) {
          extraPages += 1;
          try {
            const extraRaw: string = await httpGet(
              this.buildBatchUrl(base, actorId, q, accumulated.length),
              Store.I.token,
              REQ_TIMEOUT_MS
            );
            if (!this.canKeepBatchResp(seq, reqSess)) {
              return;
            }
            const extraParsed: LocalCopyBatchQueryResp | null = extraRaw && extraRaw.trim().length > 0
              ? JSON.parse(extraRaw) as LocalCopyBatchQueryResp : null;
            if (extraParsed === null || extraParsed.ok === false) {
              tailFailed = true;
              break;
            }
            const moreItems: LocalCopyBatchItem[] = extraParsed.items !== undefined && Array.isArray(extraParsed.items)
              ? extraParsed.items : [];
            const beforeLen: number = accumulated.length;
            this.appendUniqueBatchItems(accumulated, seenIds, moreItems);
            nextHasMore = extraParsed.has_more === true;
            if (moreItems.length === 0 || accumulated.length === beforeLen) {
              break;
            }
          } catch (_tailErr) {
            if (!this.canKeepBatchResp(seq, reqSess)) {
              return;
            }
            tailFailed = true;
            break;
          }
        }
        if (tailFailed && prevItemsSnap.length > accumulated.length) {
          this.appendUniqueBatchItems(accumulated, seenIds, prevItemsSnap);
        }
        this.batchItems = accumulated;
      } else {
        this.batchItems = incoming;
      }
      if (!append && preserveState) {
        this.reconcileBatchSelections(prevSelectionsSnap);
      }
      this.batchMatched = parsed.matched !== undefined && parsed.matched >= 0 ? parsed.matched : this.batchItems.length;
      this.batchTotal = parsed.total !== undefined && parsed.total >= 0 ? parsed.total : this.batchItems.length;
      this.batchHasMore = nextHasMore;
      this.batchQueriedOnce = true;
      this.batchErrorText = '';
      this.batchLoading = false;
      this.batchLoadingMore = false;
    } catch (e) {
      if (!this.canKeepBatchResp(seq, reqSess)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.batchErrorText = lcFriendlyError(errMsg, '批量预检失败，请稍后重试');
      this.batchLoading = false;
      this.batchLoadingMore = false;
    }
  }

  private startBatchTextSearch(): void {
    if (this.isBusy()) {
      return;
    }
    this.batchActor = null;
    this.batchAppliedQuery = this.batchQueryInput.trim();
    this.queryBatch(0, false);
  }

  private pickBatchActor(actor: LocalCopyBatchActor): void {
    if (this.isBusy() || actor.id === undefined || actor.id <= 0) {
      return;
    }
    this.batchActor = actor;
    this.batchAppliedQuery = '';
    this.queryBatch(0, false);
  }

  private clearBatchActor(): void {
    if (this.isBusy()) {
      return;
    }
    this.batchActor = null;
    if (this.batchQueryInput.trim().length > 0) {
      this.batchAppliedQuery = this.batchQueryInput.trim();
      this.queryBatch(0, false);
    } else {
      this.batchItems = [];
      this.batchSelections = [];
      this.batchSkipStats = lcEmptySkipStats();
      this.batchMatched = 0;
      this.batchTotal = 0;
      this.batchHasMore = false;
      this.batchQueriedOnce = false;
    }
  }

  private isBatchSourceSelected(sourceId: number): boolean {
    for (let i: number = 0; i < this.batchSelections.length; i++) {
      if (this.batchSelections[i].sourceId === sourceId) {
        return true;
      }
    }
    return false;
  }

  private toggleBatchSource(item: LocalCopyBatchItem, src: LocalCopySource): void {
    if (!this.canManage || this.isBusy()) {
      return;
    }
    const sid: number = lcSourceId(src);
    const mid: number = lcBatchItemId(item);
    const choice: string = lcSourceChoice(src);
    if (sid <= 0 || mid <= 0 || choice.length === 0) {
      return;
    }
    if (!lcBatchSourceCanSave(src, this.batchTargetKey, this.targets.length > 0)) {
      return;
    }
    const next: BatchSelectionEntry[] = [];
    let removed: boolean = false;
    for (let i: number = 0; i < this.batchSelections.length; i++) {
      if (this.batchSelections[i].sourceId === sid) {
        removed = true;
      } else {
        next.push(this.batchSelections[i]);
      }
    }
    if (!removed) {
      if (next.length >= this.maxChoices) {
        this.batchErrorText = `单次最多选择 ${this.maxChoices} 份文件，请先取消部分文件`;
        return;
      }
      const entry: BatchSelectionEntry = {
        itemId: mid,
        itemLabel: lcBatchItemLabel(item),
        sourceId: sid,
        sourceLabel: lcSourceDisplayTitle(src),
        targetKey: this.batchTargetKey,
        choice: choice,
        sizeBytes: lcSourceSize(src)
      };
      next.push(entry);
    }
    this.batchErrorText = '';
    this.batchConfirmOpen = false;
    this.batchSelections = next;
  }

  private selectAllUnambiguous(): void {
    if (!this.canManage || this.isBusy() || this.batchTargetKey.length === 0) {
      return;
    }
    const next: BatchSelectionEntry[] = [];
    let alreadyLocal: number = 0;
    let ambiguous: number = 0;
    let limitReached: number = 0;

    for (let i: number = 0; i < this.batchItems.length; i++) {
      const item: LocalCopyBatchItem = this.batchItems[i];
      const mid: number = lcBatchItemId(item);
      if (mid <= 0) {
        continue;
      }
      if (item.has_local === true) {
        alreadyLocal += 1;
        continue;
      }
      const chosen: LocalCopySource[] = lcUnambiguousSources(item, this.batchTargetKey, this.targets.length > 0);
      if (chosen.length === 0) {
        ambiguous += 1;
        continue;
      }
      if (next.length + chosen.length > this.maxChoices) {
        limitReached += 1;
        continue;
      }
      const itemLabel: string = lcBatchItemLabel(item);
      for (let j: number = 0; j < chosen.length; j++) {
        const s: LocalCopySource = chosen[j];
        const entry: BatchSelectionEntry = {
          itemId: mid,
          itemLabel: itemLabel,
          sourceId: lcSourceId(s),
          sourceLabel: lcSourceDisplayTitle(s),
          targetKey: this.batchTargetKey,
          choice: lcSourceChoice(s),
          sizeBytes: lcSourceSize(s)
        };
        next.push(entry);
      }
    }

    this.batchSelections = next;
    this.batchConfirmOpen = false;
    this.batchErrorText = '';
    const stats: BatchSkipStats = {
      applied: true,
      alreadyLocal: alreadyLocal,
      ambiguous: ambiguous,
      limitReached: limitReached,
      selectedCount: next.length
    };
    this.batchSkipStats = stats;
  }

  private batchSummary(): BatchSummaryStats {
    const itemIds: number[] = [];
    let knownBytes: number = 0;
    let unknownCount: number = 0;
    for (let i: number = 0; i < this.batchSelections.length; i++) {
      const e: BatchSelectionEntry = this.batchSelections[i];
      if (itemIds.indexOf(e.itemId) < 0) {
        itemIds.push(e.itemId);
      }
      if (e.sizeBytes > 0) {
        knownBytes += e.sizeBytes;
      } else {
        unknownCount += 1;
      }
    }
    const unselectedItems: number = Math.max(0, this.batchItems.length - itemIds.length);
    const out: BatchSummaryStats = {
      fileCount: this.batchSelections.length,
      itemCount: itemIds.length,
      knownBytes: knownBytes,
      unknownCount: unknownCount,
      unselectedItemCount: unselectedItems
    };
    return out;
  }

  private batchSummaryText(): string {
    const st: BatchSummaryStats = this.batchSummary();
    const knownText: string = st.knownBytes > 0 ? sizeText(st.knownBytes) : '0 B';
    return `当前已选 ${st.fileCount} / ${this.maxChoices} 份文件（涉及 ${st.itemCount} 部影片） · 已知大小 ${knownText} · 未知大小 ${st.unknownCount} 份`;
  }

  private controlReceiptHeader(): string {
    const rec: ControlReceiptView | null = this.controlReceipt;
    if (rec === null) {
      return '';
    }
    const actText: string = rec.action === 'pause' ? '暂停' : '继续/重试';
    return `批量${actText}回执：已受理 ${rec.acceptedCount} 项，未受理 ${rec.rejected.length} 项`;
  }

  private controlReceiptRejected(): ResolvedRejectLine[] {
    const rec: ControlReceiptView | null = this.controlReceipt;
    return rec !== null ? rec.rejected.slice(0, 8) : [];
  }

  private managePendingDiscardLabel(): string {
    const job: LocalCopyJob | null = this.pendingDiscardJob;
    if (job === null) {
      return '';
    }
    const src: string = lcJobSourceLabel(job);
    return src.length > 0 ? `${lcJobTitle(job)} · ${src}` : lcJobTitle(job);
  }

  private activeBatchActorName(): string {
    const actor: LocalCopyBatchActor | null = this.batchActor;
    return actor !== null && actor.name !== undefined ? lcSanitizeText(actor.name, '演员') : '';
  }

  private batchReceiptSummaryText(): string {
    const rec: BatchReceiptView | null = this.batchReceipt;
    if (rec === null) {
      return '';
    }
    return `新建排队：${rec.submitted} 份 · 已有记录：${rec.existing} 份 · 未受理：${rec.rejected.length} 份`;
  }

  private batchReceiptRejected(): ResolvedRejectLine[] {
    const rec: BatchReceiptView | null = this.batchReceipt;
    return rec !== null ? rec.rejected.slice(0, 10) : [];
  }

  private resolveBatchRejectLabel(sourceId: number | undefined, snapshot: BatchSelectionEntry[]): string {
    if (sourceId === undefined || sourceId <= 0) {
      return '未指定文件';
    }
    for (let i: number = 0; i < snapshot.length; i++) {
      if (snapshot[i].sourceId === sourceId) {
        return `${snapshot[i].itemLabel} · ${snapshot[i].sourceLabel}`;
      }
    }
    for (let i: number = 0; i < this.batchItems.length; i++) {
      const list: LocalCopySource[] = lcBatchItemSources(this.batchItems[i]);
      for (let j: number = 0; j < list.length; j++) {
        if (lcSourceId(list[j]) === sourceId) {
          return `${lcBatchItemLabel(this.batchItems[i])} · ${lcSourceDisplayTitle(list[j])}`;
        }
      }
    }
    return `版本 #${sourceId}`;
  }

  private async submitBatchSelection(): Promise<void> {
    this.syncIdentity();
    if (!this.canManage || this.isBusy() || this.batchSelections.length === 0) {
      return;
    }
    if (this.batchSelections.length > this.maxChoices) {
      this.batchErrorText = `单次最多提交 ${this.maxChoices} 份文件`;
      return;
    }
    const base: string = lcServerBase();
    if (base.length === 0) {
      return;
    }

    const snapshot: BatchSelectionEntry[] = this.batchSelections.slice();
    const reqItems: LocalCopyBatchSubmitItem[] = [];
    for (let i: number = 0; i < snapshot.length; i++) {
      const e: BatchSelectionEntry = snapshot[i];
      const one: LocalCopyBatchSubmitItem = {
        item_id: e.itemId,
        source_id: e.sourceId,
        target_library_key: e.targetKey,
        choice: e.choice
      };
      reqItems.push(one);
    }

    const seq: number = ++this.batchSeq;
    const reqSess: AccountSession = this.boundSession;
    this.actingKey = 'batch:submit';
    this.batchErrorText = '';
    this.batchReceipt = null;

    try {
      const payload: LocalCopyBatchSubmitReq = { items: reqItems };
      const raw: string = await httpPost(
        `${base}/api/v1/local-copies/batch`,
        Store.I.token,
        JSON.stringify(payload),
        REQ_TIMEOUT_MS
      );
      if (!this.canKeepBatchResp(seq, reqSess)) {
        return;
      }
      const parsed: LocalCopyBatchSubmitResp | null = raw && raw.trim().length > 0
        ? JSON.parse(raw) as LocalCopyBatchSubmitResp : null;
      if (parsed === null || parsed.ok === false) {
        const srvErr: string = parsed !== null ? lcExtractRespErr(parsed.message, parsed.error, parsed.detail) : '';
        this.batchErrorText = lcFriendlyError(srvErr, '批量提交保存失败，请刷新预检后再试');
        this.actingKey = '';
        return;
      }
      const rawRej: LocalCopyBatchReject[] = parsed.rejected !== undefined && Array.isArray(parsed.rejected)
        ? parsed.rejected : [];
      const resolvedRej: ResolvedRejectLine[] = [];
      for (let i: number = 0; i < rawRej.length; i++) {
        const line: ResolvedRejectLine = {
          key: `brej-${i}-${rawRej[i].source_id ?? 0}`,
          label: this.resolveBatchRejectLabel(rawRej[i].source_id, snapshot),
          reason: lcSanitizeText(rawRej[i].message, '未通过服务端复核')
        };
        resolvedRej.push(line);
      }
      const rec: BatchReceiptView = {
        submitted: parsed.submitted !== undefined && parsed.submitted >= 0 ? parsed.submitted : 0,
        existing: parsed.existing !== undefined && parsed.existing >= 0 ? parsed.existing : 0,
        rejected: resolvedRej
      };
      this.batchReceipt = rec;
      this.batchConfirmOpen = false;
      this.batchSelections = [];
      this.batchSkipStats = lcEmptySkipStats();
      this.actingKey = '';
    } catch (e) {
      if (!this.canKeepBatchResp(seq, reqSess)) {
        return;
      }
      const errMsg: string = e instanceof Error ? e.message : String(e);
      this.batchErrorText = lcFriendlyError(errMsg, '批量提交保存失败，请稍后重试');
      this.actingKey = '';
    }
  }

  @Builder
  renderBucketChip(key: string, label: string) {
    Text(`${label} ${key === 'active' ? this.countActive : key === 'attention' ? this.countAttention :
      key === 'ready' ? this.countReady : this.countAll}`)
      .fontSize(Theme.T_META)
      .fontWeight(this.bucket === key ? FontWeight.Medium : FontWeight.Normal)
      .fontColor(this.bucket === key ? Theme.ACCENT_INK : Theme.TEXT_DIM)
      .backgroundColor(this.bucket === key ? Theme.ACCENT_SOFT : Theme.CARD_HI)
      .border({ width: 1, color: this.bucket === key ? Theme.accentAlpha(0.42) : Theme.STROKE })
      .borderRadius(Theme.R_PILL)
      .padding({ left: 10, right: 10, top: 5, bottom: 5 })
      .margin({ right: Theme.G_XS, bottom: Theme.G_XS })
      .onClick(() => {
        this.switchBucket(key);
      })
  }

  private queueSummaryLine(): string {
    const parts: string[] = [];
    if (this.queueWaiting > 0) {
      parts.push(`排队 ${this.queueWaiting}`);
    }
    if (this.queuePaused > 0) {
      parts.push(`已暂停 ${this.queuePaused}`);
    }
    if (this.queueFailed > 0) {
      parts.push(`需核对 ${this.queueFailed}`);
    }
    return parts.join(' · ');
  }

  private toggleBatchSelect(): void {
    if (this.isBusy()) {
      return;
    }
    this.batchSelectOpen = !this.batchSelectOpen;
    if (!this.batchSelectOpen) {
      this.selectedJobIds = [];
      this.pendingControlAction = '';
    }
  }

  // Read the observed job at render and tap time. Builder arguments passed by
  // value keep the byte count and actions from the first render.
  private displayedCopy(): LocalCopyJob {
    return this.queueCurrent ?? {};
  }

  @Builder
  renderQueueCurrentHero() {
    Column({ space: Theme.G_XS }) {
      Row({ space: Theme.G_XS }) {
        Text('正在处理')
          .fontSize(Theme.T_META)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.ON_ACCENT)
          .backgroundColor(Theme.ACCENT)
          .padding({ left: 8, right: 8, top: 2, bottom: 2 })
          .borderRadius(Theme.R_PILL)

        Text(lcJobStateBadge(this.displayedCopy()).text)
          .fontSize(Theme.T_META)
          .fontColor(lcJobStateBadge(this.displayedCopy()).color)
          .backgroundColor(lcJobStateBadge(this.displayedCopy()).bg)
          .padding({ left: 7, right: 7, top: 2, bottom: 2 })
          .borderRadius(Theme.R_PILL)

        Blank()

        if (this.canManage && this.displayedCopy().can_pause === true && this.displayedCopy().pausing !== true) {
          Text(this.actingKey === `job:pause:${lcJobId(this.displayedCopy())}` ? '暂停中…' : '暂停')
            .fontSize(Theme.T_META)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
            .backgroundColor(Theme.CARD)
            .border({ width: 1, color: Theme.STROKE_HI })
            .borderRadius(Theme.R_PILL)
            .padding({ left: 10, right: 10, top: 4, bottom: 4 })
            .opacity(this.isBusy() ? 0.5 : 1)
            .onClick(() => {
              this.runSingleJobAction(this.displayedCopy(), 'pause');
            })
        } else if (this.displayedCopy().pausing === true) {
          Text('正在暂停…')
            .fontSize(Theme.T_META)
            .fontColor(Theme.GOLD)
        } else if (this.canManage && this.displayedCopy().can_retry === true) {
          Text(this.actingKey === `job:retry:${lcJobId(this.displayedCopy())}` ? '提交中…' : lcContinueLabel(this.displayedCopy()))
            .fontSize(Theme.T_META)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ACCENT_INK)
            .backgroundColor(Theme.ACCENT_SOFT)
            .border({ width: 1, color: Theme.accentAlpha(0.35) })
            .borderRadius(Theme.R_PILL)
            .padding({ left: 10, right: 10, top: 4, bottom: 4 })
            .opacity(this.isBusy() ? 0.5 : 1)
            .onClick(() => {
              this.runSingleJobAction(this.displayedCopy(), 'retry');
            })
        }
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      Row({ space: 4 }) {
        Text(lcJobTitle(this.displayedCopy()))
          .fontSize(Theme.T_BODY)
          .fontWeight(FontWeight.Bold)
          .fontColor(Theme.TEXT)
          .maxLines(2)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .layoutWeight(1)

        if ((this.displayedCopy().item_id ?? 0) > 0) {
          Text('›')
            .fontSize(Theme.T_BODY)
            .fontColor(Theme.TEXT_FAINT)
        }
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)
      .onClick(() => {
        this.openItemDetail(this.displayedCopy().item_id);
      })

      if (lcJobSourceLabel(this.displayedCopy()).length > 0 || lcJobTargetName(this.displayedCopy(), this.targets).length > 0) {
        Text(lcJobTargetName(this.displayedCopy(), this.targets).length > 0
          ? (lcJobSourceLabel(this.displayedCopy()).length > 0 ? `${lcJobSourceLabel(this.displayedCopy())} → ${lcJobTargetName(this.displayedCopy(), this.targets)}` : `目标：${lcJobTargetName(this.displayedCopy(), this.targets)}`)
          : lcJobSourceLabel(this.displayedCopy()))
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .maxLines(2)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
      }

      if (lcJobStageHint(this.displayedCopy()).length > 0) {
        Text(lcJobStageHint(this.displayedCopy()))
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
      }

      if (lcJobTotalBytes(this.displayedCopy()) > 0) {
        Column({ space: 4 }) {
          Row({ space: Theme.G_XS }) {
            Text(`${sizeText(lcJobCopiedBytes(this.displayedCopy())) || '0 B'} / ${sizeText(lcJobTotalBytes(this.displayedCopy()))}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
            Text(`${lcJobPercent(this.displayedCopy())}%`)
              .fontSize(Theme.T_BODY)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
          }
          .width('100%')
          .alignItems(VerticalAlign.Center)

          Stack({ alignContent: Alignment.Start }) {
            Column()
              .width('100%')
              .height(6)
              .borderRadius(3)
              .backgroundColor(Theme.CARD_HI)
            Column()
              .width(`${lcJobPercent(this.displayedCopy())}%`)
              .height(6)
              .borderRadius(3)
              .backgroundColor(Theme.ACCENT)
          }
          .width('100%')
        }
        .width('100%')
      } else {
        Text(lcJobUnknownSizeText(this.displayedCopy()))
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }

      if (lcFormatRate(this.displayedCopy().rate_bps).length > 0 || lcFormatEta(this.displayedCopy().eta_seconds).length > 0) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          if (lcFormatRate(this.displayedCopy().rate_bps).length > 0) {
            Text(`速度 ${lcFormatRate(this.displayedCopy().rate_bps)}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.ACCENT_INK)
              .margin({ right: Theme.G_S })
          }
          if (lcFormatEta(this.displayedCopy().eta_seconds).length > 0) {
            Text(`还需${lcFormatEta(this.displayedCopy().eta_seconds)}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
          }
        }
        .width('100%')
      }

      if (this.queueWaiting > 0 || this.queueNextTitles.length > 0) {
        Divider().color(Theme.STROKE).strokeWidth(1).margin({ top: 2 })
        Column({ space: 3 }) {
          Text(this.queueWaiting > 0 ? `接下来（共 ${this.queueWaiting} 项排队）` : '接下来')
            .fontSize(Theme.T_META)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')
          ForEach(
            this.queueNextTitles,
            (title: string, idx: number) => {
              Text(`${idx + 1}. ${title}`)
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .width('100%')
            },
            (title: string, idx: number) => `qnext-${idx}-${title}-${this.themeEpoch}`
          )
          if (this.queueWaiting > this.queueNextTitles.length && this.queueNextTitles.length > 0) {
            Text(`另有 ${this.queueWaiting - this.queueNextTitles.length} 项排队等待`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_FAINT)
              .width('100%')
          }
        }
        .width('100%')
      }

      if (this.queuePaused > 0 || this.queueFailed > 0) {
        Row({ space: Theme.G_XS }) {
          Text(this.queueSummaryLine())
            .fontSize(Theme.T_META)
            .fontColor(Theme.TEXT_FAINT)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .layoutWeight(1)
          if (this.bucket !== 'attention') {
            Text('查看待处理 ›')
              .fontSize(Theme.T_META)
              .fontColor(Theme.GOLD)
              .onClick(() => {
                this.switchBucket('attention');
              })
          }
        }
        .width('100%')
        .alignItems(VerticalAlign.Center)
      }
    }
    .width('100%')
    .padding(Theme.G_S)
    .backgroundColor(Theme.BG_RAISED)
    .borderRadius(Theme.RADIUS)
    .border({ width: 1, color: Theme.accentAlpha(0.45) })
  }

  @Builder
  renderQueueIdleSummary() {
    Column({ space: Theme.G_XS }) {
      Row({ space: Theme.G_XS }) {
        Text(this.queueWaiting > 0 ? '等待开始' : '暂无任务正在保存')
          .fontSize(Theme.T_META)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT)
          .layoutWeight(1)
        if ((this.queuePaused > 0 || this.queueFailed > 0) && this.bucket !== 'attention') {
          Text('查看待处理 ›')
            .fontSize(Theme.T_META)
            .fontColor(Theme.GOLD)
            .onClick(() => {
              this.switchBucket('attention');
            })
        }
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      if (this.queueSummaryLine().length > 0) {
        Text(this.queueSummaryLine())
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
      }

      if (this.queueNextTitles.length > 0) {
        Column({ space: 3 }) {
          Text('下一项清单')
            .fontSize(Theme.T_META)
            .fontColor(Theme.TEXT_FAINT)
            .width('100%')
          ForEach(
            this.queueNextTitles,
            (title: string, idx: number) => {
              Text(`${idx + 1}. ${title}`)
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT)
                .maxLines(1)
                .textOverflow({ overflow: TextOverflow.Ellipsis })
                .width('100%')
            },
            (title: string, idx: number) => `inext-${idx}-${title}-${this.themeEpoch}`
          )
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding(Theme.G_S)
    .backgroundColor(Theme.BG_RAISED)
    .borderRadius(Theme.RADIUS)
    .border({ width: 1, color: Theme.STROKE })
  }

  @Builder
  renderCompactCurrentPointer(job: LocalCopyJob, badge: LocalCopyBadge) {
    Row({ space: Theme.G_XS }) {
      if (this.canManage && (this.batchSelectOpen || this.selectedJobIds.length > 0) &&
        (job.can_pause === true || job.can_retry === true)) {
        Text(this.isJobSelected(lcJobId(job)) ? '✓' : '○')
          .fontSize(Theme.T_META)
          .fontColor(this.isJobSelected(lcJobId(job)) ? Theme.ON_ACCENT : Theme.TEXT_DIM)
          .width(20)
          .height(20)
          .textAlign(TextAlign.Center)
          .borderRadius(10)
          .backgroundColor(this.isJobSelected(lcJobId(job)) ? Theme.ACCENT : Theme.CARD_HI)
          .border({ width: 1, color: this.isJobSelected(lcJobId(job)) ? Theme.ACCENT : Theme.STROKE_HI })
          .onClick(() => {
            this.toggleSelectJob(job);
          })
      }

      Text(badge.text)
        .fontSize(Theme.T_META)
        .fontColor(badge.color)
        .backgroundColor(badge.bg)
        .padding({ left: 6, right: 6, top: 2, bottom: 2 })
        .borderRadius(Theme.R_PILL)

      Text(lcJobTitle(job))
        .fontSize(Theme.T_META)
        .fontColor(Theme.TEXT)
        .maxLines(1)
        .textOverflow({ overflow: TextOverflow.Ellipsis })
        .layoutWeight(1)
        .onClick(() => {
          this.openItemDetail(job.item_id);
        })

      Text('进度见上方')
        .fontSize(Theme.T_META)
        .fontColor(Theme.TEXT_FAINT)
    }
    .width('100%')
    .padding({ left: Theme.G_S, right: Theme.G_S, top: 8, bottom: 8 })
    .backgroundColor(Theme.BG_RAISED)
    .borderRadius(Theme.RADIUS)
    .border({
      width: 1,
      color: this.isJobSelected(lcJobId(job)) ? Theme.accentAlpha(0.48) : Theme.STROKE
    })
    .alignItems(VerticalAlign.Center)
  }

  @Builder
  renderManageJobCard(job: LocalCopyJob, badge: LocalCopyBadge) {
    Column({ space: Theme.G_XS }) {
      Row({ space: Theme.G_XS }) {
        if (this.canManage && (this.batchSelectOpen || this.selectedJobIds.length > 0) &&
          (job.can_pause === true || job.can_retry === true)) {
          Text(this.isJobSelected(lcJobId(job)) ? '✓' : '○')
            .fontSize(Theme.T_META)
            .fontColor(this.isJobSelected(lcJobId(job)) ? Theme.ON_ACCENT : Theme.TEXT_DIM)
            .width(20)
            .height(20)
            .textAlign(TextAlign.Center)
            .borderRadius(10)
            .backgroundColor(this.isJobSelected(lcJobId(job)) ? Theme.ACCENT : Theme.CARD_HI)
            .border({ width: 1, color: this.isJobSelected(lcJobId(job)) ? Theme.ACCENT : Theme.STROKE_HI })
            .onClick(() => {
              this.toggleSelectJob(job);
            })
        }

        Row({ space: 3 }) {
          Text(lcJobTitle(job))
            .fontSize(Theme.T_BODY)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.TEXT)
            .maxLines(1)
            .textOverflow({ overflow: TextOverflow.Ellipsis })
            .layoutWeight(1)

          if (job.item_id !== undefined && job.item_id > 0) {
            Text('›')
              .fontSize(Theme.T_BODY)
              .fontColor(Theme.TEXT_FAINT)
          }
        }
        .layoutWeight(1)
        .alignItems(VerticalAlign.Center)
        .onClick(() => {
          this.openItemDetail(job.item_id);
        })

        Text(badge.text)
          .fontSize(Theme.T_META)
          .fontColor(badge.color)
          .backgroundColor(badge.bg)
          .padding({ left: 7, right: 7, top: 2, bottom: 2 })
          .borderRadius(Theme.R_PILL)
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      if (lcJobSourceLabel(job).length > 0 || lcJobTargetName(job, this.targets).length > 0) {
        Text(lcJobTargetName(job, this.targets).length > 0
          ? (lcJobSourceLabel(job).length > 0 ? `${lcJobSourceLabel(job)} → ${lcJobTargetName(job, this.targets)}` : `目标：${lcJobTargetName(job, this.targets)}`)
          : lcJobSourceLabel(job))
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .maxLines(2)
          .textOverflow({ overflow: TextOverflow.Ellipsis })
          .width('100%')
      }

      if (lcJobStageHint(job).length > 0) {
        Text(lcJobStageHint(job))
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
      }

      if (lcJobTotalBytes(job) > 0 && (lcJobIsActive(job) || lcJobState(job) === 'paused')) {
        Column({ space: 4 }) {
          Row({ space: Theme.G_XS }) {
            Text(`${sizeText(lcJobCopiedBytes(job)) || '0 B'} / ${sizeText(lcJobTotalBytes(job))}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_FAINT)
              .maxLines(1)
              .textOverflow({ overflow: TextOverflow.Ellipsis })
              .layoutWeight(1)
            Text(`${lcJobPercent(job)}%`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.ACCENT_INK)
          }
          .width('100%')

          Stack({ alignContent: Alignment.Start }) {
            Column()
              .width('100%')
              .height(4)
              .borderRadius(2)
              .backgroundColor(Theme.CARD_HI)
            Column()
              .width(`${lcJobPercent(job)}%`)
              .height(4)
              .borderRadius(2)
              .backgroundColor(Theme.ACCENT)
          }
          .width('100%')
        }
        .width('100%')
      } else if (lcJobTotalBytes(job) <= 0 && (lcJobIsActive(job) || lcJobState(job) === 'paused')) {
        Text(lcJobUnknownSizeText(job))
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }

      if (lcFormatRate(job.rate_bps).length > 0 || lcFormatEta(job.eta_seconds).length > 0) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          if (lcFormatRate(job.rate_bps).length > 0) {
            Text(`速度 ${lcFormatRate(job.rate_bps)}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
              .margin({ right: Theme.G_S })
          }
          if (lcFormatEta(job.eta_seconds).length > 0) {
            Text(`预计剩余 ${lcFormatEta(job.eta_seconds)}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
          }
        }
        .width('100%')
      }

      if (lcJobResumeBytes(job) > 0) {
        Text(`已保留 ${sizeText(lcJobResumeBytes(job))}，可以接着复制`)
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')
      } else if (job.can_retry === true && lcJobState(job) === 'failed' && job.verify_only !== true) {
        Text('重试时将从头复制')
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }

      if (lcJobNote(job).length > 0) {
        Text(lcJobNote(job))
          .fontSize(Theme.T_META)
          .fontColor(lcJobState(job) === 'failed' ? Theme.DANGER : Theme.TEXT_DIM)
          .width('100%')
      }

      if (lcFormatTime(job.updated_at).length > 0) {
        Text(`更新于 ${lcFormatTime(job.updated_at)}`)
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      }

      if (this.canManage && (job.can_pause === true || job.can_retry === true || job.can_discard === true)) {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          if (job.can_pause === true && job.pausing !== true) {
            Text(this.actingKey === `job:pause:${lcJobId(job)}` ? '暂停中…' : '暂停')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT)
              .backgroundColor(Theme.CARD_HI)
              .border({ width: 1, color: Theme.STROKE_HI })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ right: Theme.G_XS, top: 2 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                this.runSingleJobAction(job, 'pause');
              })
          }

          if (job.can_retry === true) {
            Text(this.actingKey === `job:retry:${lcJobId(job)}` ? '提交中…' : lcContinueLabel(job))
              .fontSize(Theme.T_META)
              .fontColor(Theme.ACCENT_INK)
              .backgroundColor(Theme.ACCENT_SOFT)
              .border({ width: 1, color: Theme.accentAlpha(0.35) })
              .borderRadius(Theme.R_PILL)
              .padding({ left: 10, right: 10, top: 5, bottom: 5 })
              .margin({ right: Theme.G_XS, top: 2 })
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                this.runSingleJobAction(job, 'retry');
              })
          }

          if (job.can_discard === true) {
            if (this.expandedDangerJobId === lcJobId(job)) {
              Text('丢弃暂存')
                .fontSize(Theme.T_META)
                .fontColor(Theme.DANGER)
                .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
                .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.35) })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                .margin({ right: Theme.G_XS, top: 2 })
                .opacity(this.isBusy() ? 0.5 : 1)
                .onClick(() => {
                  if (!this.isBusy()) {
                    this.pendingDiscardJob = job;
                  }
                })
              Text('收起')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_FAINT)
                .padding({ left: 6, right: 6, top: 5, bottom: 5 })
                .margin({ top: 2 })
                .onClick(() => {
                  this.expandedDangerJobId = '';
                })
            } else {
              Text('更多')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_DIM)
                .backgroundColor(Theme.CARD_HI)
                .border({ width: 1, color: Theme.STROKE })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                .margin({ top: 2 })
                .onClick(() => {
                  this.expandedDangerJobId = lcJobId(job);
                })
            }
          }
        }
        .width('100%')
      }
    }
    .width('100%')
    .padding(Theme.G_S)
    .backgroundColor(Theme.BG_RAISED)
    .borderRadius(Theme.RADIUS)
    .border({
      width: 1,
      color: this.isJobSelected(lcJobId(job)) ? Theme.accentAlpha(0.48) : Theme.STROKE
    })
  }

  @Builder
  renderJobsPanel() {
    Column({ space: Theme.G_S }) {
      if (this.hasQueueSnapshot) {
        if (this.queueCurrent !== null) {
          this.renderQueueCurrentHero()
        } else if (this.queueWaiting > 0 || this.queuePaused > 0 || this.queueFailed > 0 || this.queueNextTitles.length > 0) {
          this.renderQueueIdleSummary()
        }
      }

      Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
        this.renderBucketChip('recent', '全部')
        this.renderBucketChip('active', '进行中')
        this.renderBucketChip('attention', '待处理')
        this.renderBucketChip('ready', '已完成')
        if (this.canManage && (this.loadedActionableCount('pause') > 0 || this.loadedActionableCount('retry') > 0 || this.selectedJobIds.length > 0)) {
          Text(this.batchSelectOpen || this.selectedJobIds.length > 0
            ? (this.selectedJobIds.length > 0 ? `完成选择 (${this.selectedJobIds.length})` : '完成选择')
            : '批量选择')
            .fontSize(Theme.T_META)
            .fontWeight(this.batchSelectOpen || this.selectedJobIds.length > 0 ? FontWeight.Medium : FontWeight.Normal)
            .fontColor(this.batchSelectOpen || this.selectedJobIds.length > 0 ? Theme.ACCENT_INK : Theme.TEXT_DIM)
            .backgroundColor(this.batchSelectOpen || this.selectedJobIds.length > 0 ? Theme.ACCENT_SOFT : Theme.CARD_HI)
            .border({ width: 1, color: this.batchSelectOpen || this.selectedJobIds.length > 0 ? Theme.accentAlpha(0.42) : Theme.STROKE })
            .borderRadius(Theme.R_PILL)
            .padding({ left: 10, right: 10, top: 5, bottom: 5 })
            .margin({ bottom: Theme.G_XS })
            .onClick(() => {
              this.toggleBatchSelect();
            })
        }
      }
      .width('100%')

      Row({ space: Theme.G_XS }) {
        TextInput({ text: this.searchInput, placeholder: '按番号或片名筛选任务' })
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT)
          .placeholderColor(Theme.TEXT_FAINT)
          .backgroundColor(Theme.BG_RAISED)
          .border({ width: 1, color: Theme.STROKE })
          .borderRadius(Theme.RADIUS)
          .height(34)
          .layoutWeight(1)
          .onChange((v: string) => {
            this.searchInput = v;
          })
          .onSubmit(() => {
            this.applyJobSearch();
          })

        Text('筛选')
          .fontSize(Theme.T_META)
          .fontColor(Theme.ACCENT_INK)
          .backgroundColor(Theme.ACCENT_SOFT)
          .border({ width: 1, color: Theme.accentAlpha(0.35) })
          .borderRadius(Theme.RADIUS)
          .padding({ left: 10, right: 10, top: 7, bottom: 7 })
          .onClick(() => {
            this.applyJobSearch();
          })

        if (this.searchInput.length > 0 || this.appliedQuery.length > 0) {
          Text('清空')
            .fontSize(Theme.T_META)
            .fontColor(Theme.TEXT_DIM)
            .backgroundColor(Theme.CARD_HI)
            .borderRadius(Theme.RADIUS)
            .padding({ left: 8, right: 8, top: 7, bottom: 7 })
            .onClick(() => {
              this.clearJobSearch();
            })
        }
      }
      .width('100%')
      .alignItems(VerticalAlign.Center)

      if (this.canManage && (this.batchSelectOpen || this.selectedJobIds.length > 0) &&
        (this.loadedActionableCount('pause') > 0 || this.loadedActionableCount('retry') > 0 || this.selectedJobIds.length > 0)) {
        Column({ space: Theme.G_XS }) {
          Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
            if (this.loadedActionableCount('pause') > 0) {
              Text(`选当前可暂停 (${this.loadedActionableCount('pause')})`)
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_DIM)
                .backgroundColor(Theme.CARD_HI)
                .border({ width: 1, color: Theme.STROKE })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                .margin({ right: Theme.G_XS, bottom: Theme.G_XS })
                .onClick(() => {
                  this.selectLoadedJobsFor('pause');
                })
            }

            if (this.loadedActionableCount('retry') > 0) {
              Text(`选当前可继续 (${this.loadedActionableCount('retry')})`)
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_DIM)
                .backgroundColor(Theme.CARD_HI)
                .border({ width: 1, color: Theme.STROKE })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 8, right: 8, top: 4, bottom: 4 })
                .margin({ right: Theme.G_XS, bottom: Theme.G_XS })
                .onClick(() => {
                  this.selectLoadedJobsFor('retry');
                })
            }

            if (this.selectedJobIds.length > 0) {
              Text(`清空已选 (${this.selectedJobIds.length})`)
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_FAINT)
                .padding({ left: 6, right: 6, top: 4, bottom: 4 })
                .margin({ bottom: Theme.G_XS })
                .onClick(() => {
                  this.selectedJobIds = [];
                  this.pendingControlAction = '';
                })
            }
          }
          .width('100%')

          if (this.selectedJobIds.length > 0) {
            Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
              if (this.selectedIdsForAction('pause').length > 0) {
                Text(`批量暂停 (${this.selectedIdsForAction('pause').length})`)
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT)
                  .backgroundColor(Theme.CARD_HI)
                  .border({ width: 1, color: Theme.STROKE_HI })
                  .borderRadius(Theme.R_PILL)
                  .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                  .margin({ right: Theme.G_XS, bottom: 2 })
                  .onClick(() => {
                    this.pendingControlAction = 'pause';
                  })
              }
              if (this.selectedIdsForAction('retry').length > 0) {
                Text(`批量核对并继续 (${this.selectedIdsForAction('retry').length})`)
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.ACCENT_INK)
                  .backgroundColor(Theme.ACCENT_SOFT)
                  .border({ width: 1, color: Theme.accentAlpha(0.35) })
                  .borderRadius(Theme.R_PILL)
                  .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                  .margin({ bottom: 2 })
                  .onClick(() => {
                    this.pendingControlAction = 'retry';
                  })
              }
            }
            .width('100%')
          }

          if (this.pendingControlAction.length > 0) {
            Column({ space: Theme.G_XS }) {
              Text(this.pendingControlAction === 'pause'
                ? `确认暂停当前已选中的 ${this.selectedIdsForAction('pause').length} 项任务？（仅作用于已勾选范围，不扩大范围）`
                : `确认核对并继续当前已选中的 ${this.selectedIdsForAction('retry').length} 项任务？（继续前自动核对来源与断点）`)
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT)
                .width('100%')

              Row({ space: Theme.G_S }) {
                Text('取消')
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_DIM)
                  .layoutWeight(1)
                  .textAlign(TextAlign.Center)
                  .padding({ top: 7, bottom: 7 })
                  .backgroundColor(Theme.CARD)
                  .border({ width: 1, color: Theme.STROKE })
                  .borderRadius(Theme.R_PILL)
                  .onClick(() => {
                    this.pendingControlAction = '';
                  })

                Text(this.actingKey.indexOf('control:') === 0 ? '提交中…' : '确认执行')
                  .fontSize(Theme.T_META)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.ON_ACCENT)
                  .layoutWeight(1)
                  .textAlign(TextAlign.Center)
                  .padding({ top: 7, bottom: 7 })
                  .linearGradient(Theme.ctaGradient())
                  .borderRadius(Theme.R_PILL)
                  .opacity(this.isBusy() ? 0.5 : 1)
                  .onClick(() => {
                    this.runBatchControl(this.pendingControlAction);
                  })
              }
              .width('100%')
            }
            .width('100%')
            .padding(Theme.G_S)
            .backgroundColor(Theme.CARD_HI)
            .borderRadius(Theme.RADIUS)
            .border({ width: 1, color: Theme.accentAlpha(0.40) })
          }
        }
        .width('100%')
        .padding(Theme.G_S)
        .backgroundColor(Theme.BG_RAISED)
        .borderRadius(Theme.RADIUS)
        .border({ width: 1, color: Theme.STROKE })
      }

      if (this.controlReceipt !== null) {
        Column({ space: 4 }) {
          Text(this.controlReceiptHeader())
            .fontSize(Theme.T_META)
            .fontColor(Theme.ACCENT_INK)
            .width('100%')
          ForEach(
            this.controlReceiptRejected(),
            (rej: ResolvedRejectLine) => {
              Text(`未受理 · ${rej.label}：${rej.reason}`)
                .fontSize(Theme.T_META)
                .fontColor(Theme.GOLD)
                .width('100%')
            },
            (rej: ResolvedRejectLine) => rej.key
          )
        }
        .width('100%')
        .padding(Theme.G_S)
        .backgroundColor(Theme.ACCENT_SOFT)
        .borderRadius(Theme.RADIUS)
        .border({ width: 1, color: Theme.accentAlpha(0.32) })
      }

      if (this.pendingDiscardJob !== null) {
        Column({ space: Theme.G_XS }) {
          Text('确认永久丢弃此未完成任务与暂存文件？')
            .fontSize(Theme.T_BODY)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.DANGER)
            .width('100%')
          Text(`任务：${this.managePendingDiscardLabel()}`)
            .fontSize(Theme.T_META)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')
          Text('将永久清除该未完成任务及暂存文件，操作不可恢复；原片完整保留不受影响。')
            .fontSize(Theme.T_META)
            .fontColor(Theme.TEXT_DIM)
            .width('100%')
          Row({ space: Theme.G_S }) {
            Text('取消')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
              .layoutWeight(1)
              .textAlign(TextAlign.Center)
              .padding({ top: 8, bottom: 8 })
              .backgroundColor(Theme.CARD)
              .border({ width: 1, color: Theme.STROKE })
              .borderRadius(Theme.R_PILL)
              .onClick(() => {
                if (!this.isBusy()) {
                  this.pendingDiscardJob = null;
                }
              })
            Text(this.actingKey.indexOf('discard:') === 0 ? '清除中…' : '确认永久清除')
              .fontSize(Theme.T_META)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.DANGER)
              .layoutWeight(1)
              .textAlign(TextAlign.Center)
              .padding({ top: 8, bottom: 8 })
              .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.16))
              .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.45) })
              .borderRadius(Theme.R_PILL)
              .opacity(this.isBusy() ? 0.5 : 1)
              .onClick(() => {
                this.confirmDiscardJob();
              })
          }
          .width('100%')
        }
        .width('100%')
        .padding(Theme.G_S)
        .backgroundColor(Theme.CARD_HI)
        .borderRadius(Theme.RADIUS)
        .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.45) })
      }

      if (this.jobs.length === 0) {
        Text(this.loading ? '正在查询保存任务…' : '当前筛选下暂无本地保存任务')
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
          .padding(Theme.G_S)
          .backgroundColor(Theme.BG_RAISED)
          .borderRadius(Theme.RADIUS)
          .border({ width: 1, color: Theme.STROKE })
      } else {
        Column({ space: Theme.G_XS }) {
          ForEach(
            this.jobs,
            (job: LocalCopyJob) => {
              if (this.isCurrentHeroJob(job)) {
                this.renderCompactCurrentPointer(job, lcJobStateBadge(job))
              } else {
                this.renderManageJobCard(job, lcJobStateBadge(job))
              }
            },
            (job: LocalCopyJob, idx: number) => `mjob-${idx}-${lcJobId(job)}-${lcJobState(job)}-${job.pausing === true ? 1 : 0}-${lcJobCopiedBytes(job)}-${job.rate_bps ?? ''}-${job.eta_seconds ?? ''}-${this.isCurrentHeroJob(job) ? 1 : 0}-${this.batchSelectOpen ? 1 : 0}-${this.isJobSelected(lcJobId(job)) ? 1 : 0}-${this.expandedDangerJobId === lcJobId(job) ? 1 : 0}-${this.actingKey}-${this.themeEpoch}`
          )
        }
        .width('100%')

        if (this.hasMoreJobs) {
          Text(this.loadingMore ? '加载中…' : `加载更多（每次 ${PAGE_LIMIT} 条）`)
            .fontSize(Theme.T_META)
            .fontColor(Theme.ACCENT_INK)
            .width('100%')
            .textAlign(TextAlign.Center)
            .padding({ top: Theme.G_S, bottom: Theme.G_S })
            .backgroundColor(Theme.BG_RAISED)
            .borderRadius(Theme.RADIUS)
            .border({ width: 1, color: Theme.STROKE })
            .opacity(this.isBusy() ? 0.5 : 1)
            .onClick(() => {
              if (!this.isBusy()) {
                this.loadJobs(this.jobs.length, true, false);
              }
            })
        }
      }
    }
    .width('100%')
  }

  @Builder
  renderBatchPanel() {
    Column({ space: Theme.G_S }) {
      Text('1. 先选目标片库')
        .fontSize(Theme.T_META)
        .fontWeight(FontWeight.Medium)
        .fontColor(Theme.TEXT_DIM)
        .width('100%')

      if (!this.targetsLoaded && this.batchLoading) {
        Text('正在读取可接收副本的目标片库…')
          .fontSize(Theme.T_META)
          .fontColor(Theme.TEXT_FAINT)
          .width('100%')
      } else if (this.targets.length === 0) {
        Text('当前没有启用接收副本的本地片库。请先前往「片源设置」开启接收副本，此处不会擅自更改目录。')
          .fontSize(Theme.T_META)
          .fontColor(Theme.GOLD)
          .width('100%')
          .padding(Theme.G_S)
          .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.14))
          .borderRadius(Theme.RADIUS)
          .border({ width: 1, color: Theme.alphaOf(Theme.GOLD, 0.32) })
      } else {
        Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
          ForEach(
            this.targets,
            (t: LocalCopyTarget) => {
              Column({ space: 2 }) {
                Text(lcTargetName(t))
                  .fontSize(Theme.T_META)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(lcTargetKey(t) === this.batchTargetKey ? Theme.ACCENT_INK : Theme.TEXT)
                  .maxLines(1)
                if (lcTargetFreeBytes(t) > 0) {
                  Text(`剩余 ${sizeText(lcTargetFreeBytes(t))}`)
                    .fontSize(10)
                    .fontColor(Theme.TEXT_FAINT)
                }
              }
              .alignItems(HorizontalAlign.Start)
              .padding({ left: 10, right: 10, top: 6, bottom: 6 })
              .margin({ right: Theme.G_XS, bottom: Theme.G_XS })
              .backgroundColor(lcTargetKey(t) === this.batchTargetKey ? Theme.ACCENT_SOFT : Theme.BG_RAISED)
              .border({
                width: 1,
                color: lcTargetKey(t) === this.batchTargetKey ? Theme.accentAlpha(0.50) : Theme.STROKE
              })
              .borderRadius(Theme.RADIUS)
              .onClick(() => {
                this.selectBatchTarget(lcTargetKey(t));
              })
            },
            (t: LocalCopyTarget) => `btgt-${lcTargetKey(t)}-${lcTargetKey(t) === this.batchTargetKey ? 1 : 0}-${this.themeEpoch}`
          )
        }
        .width('100%')

        Text('2. 按演员、作品名或番号预检可保存版本')
          .fontSize(Theme.T_META)
          .fontWeight(FontWeight.Medium)
          .fontColor(Theme.TEXT_DIM)
          .width('100%')

        Row({ space: Theme.G_XS }) {
          TextInput({ text: this.batchQueryInput, placeholder: '输入演员名、片名或番号' })
            .fontSize(Theme.T_META)
            .fontColor(Theme.TEXT)
            .placeholderColor(Theme.TEXT_FAINT)
            .backgroundColor(Theme.BG_RAISED)
            .border({ width: 1, color: Theme.STROKE })
            .borderRadius(Theme.RADIUS)
            .height(34)
            .layoutWeight(1)
            .onChange((v: string) => {
              this.batchQueryInput = v;
            })
            .onSubmit(() => {
              this.startBatchTextSearch();
            })

          Text(this.batchLoading ? '预检中' : '预检')
            .fontSize(Theme.T_META)
            .fontWeight(FontWeight.Medium)
            .fontColor(Theme.ON_ACCENT)
            .backgroundColor(Theme.ACCENT)
            .borderRadius(Theme.RADIUS)
            .padding({ left: 12, right: 12, top: 7, bottom: 7 })
            .opacity(this.isBusy() || !this.canManage ? 0.5 : 1)
            .onClick(() => {
              if (this.canManage) {
                this.startBatchTextSearch();
              }
            })
        }
        .width('100%')
        .alignItems(VerticalAlign.Center)

        if (this.activeBatchActorName().length > 0) {
          Row({ space: Theme.G_XS }) {
            Text(`当前按演员预检：${this.activeBatchActorName()}`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.ACCENT_INK)
              .layoutWeight(1)
            Text('清除')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
              .onClick(() => {
                this.clearBatchActor();
              })
          }
          .width('100%')
          .padding(Theme.G_XS)
          .backgroundColor(Theme.ACCENT_SOFT)
          .borderRadius(Theme.RADIUS)
        }

        if (this.batchActors.length > 0) {
          Column({ space: 4 }) {
            Text('命中演员（点选可按该演员预检）')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_FAINT)
              .width('100%')
            Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
              ForEach(
                this.batchActors,
                (a: LocalCopyBatchActor) => {
                  Text(a.works !== undefined && a.works > 0
                    ? `${lcSanitizeText(a.name, '演员')} (${a.works})`
                    : lcSanitizeText(a.name, '演员'))
                    .fontSize(Theme.T_META)
                    .fontColor(this.batchActor !== null && this.batchActor.id === a.id ? Theme.ACCENT_INK : Theme.TEXT)
                    .backgroundColor(this.batchActor !== null && this.batchActor.id === a.id ? Theme.ACCENT_SOFT : Theme.BG_RAISED)
                    .border({
                      width: 1,
                      color: this.batchActor !== null && this.batchActor.id === a.id ? Theme.accentAlpha(0.45) : Theme.STROKE
                    })
                    .borderRadius(Theme.R_PILL)
                    .padding({ left: 9, right: 9, top: 4, bottom: 4 })
                    .margin({ right: Theme.G_XS, bottom: Theme.G_XS })
                    .onClick(() => {
                      this.pickBatchActor(a);
                    })
                },
                (a: LocalCopyBatchActor, idx: number) => `ba-${idx}-${a.id ?? 0}-${this.batchActor !== null && this.batchActor.id === a.id ? 1 : 0}`
              )
            }
            .width('100%')
          }
          .width('100%')
        }

        if (this.batchErrorText.length > 0) {
          Text(this.batchErrorText)
            .fontSize(Theme.T_META)
            .fontColor(Theme.DANGER)
            .width('100%')
            .padding(Theme.G_S)
            .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
            .borderRadius(Theme.RADIUS)
            .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.35) })
        }

        if (this.batchReceipt !== null) {
          Column({ space: Theme.G_XS }) {
            Text('批量提交回执（已提交不等于已保存）')
              .fontSize(Theme.T_BODY)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .width('100%')
            Text(this.batchReceiptSummaryText())
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT)
              .width('100%')
            ForEach(
              this.batchReceiptRejected(),
              (rej: ResolvedRejectLine) => {
                Text(`未受理 · ${rej.label}：${rej.reason}`)
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.GOLD)
                  .width('100%')
              },
              (rej: ResolvedRejectLine) => rej.key
            )
            Text('查看保存任务进度 ›')
              .fontSize(Theme.T_META)
              .fontWeight(FontWeight.Medium)
              .fontColor(Theme.ACCENT_INK)
              .padding({ top: 4 })
              .onClick(() => {
                this.switchMode('jobs');
              })
          }
          .width('100%')
          .padding(Theme.G_S)
          .backgroundColor(Theme.ACCENT_SOFT)
          .borderRadius(Theme.RADIUS)
          .border({ width: 1, color: Theme.accentAlpha(0.40) })
        }

        if (this.batchQueriedOnce) {
          Column({ space: Theme.G_XS }) {
            Text(`命中含片源影片 ${this.batchMatched} 部 · 可保存到所选片库 ${this.batchTotal} 部（当前已加载 ${this.batchItems.length} 部）`)
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_DIM)
              .width('100%')

            if (this.batchItems.length > 0 && this.canManage) {
              Flex({ wrap: FlexWrap.Wrap, alignItems: ItemAlign.Center }) {
                Text('勾选单版本作品')
                  .fontSize(Theme.T_META)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.ACCENT_INK)
                  .backgroundColor(Theme.ACCENT_SOFT)
                  .border({ width: 1, color: Theme.accentAlpha(0.38) })
                  .borderRadius(Theme.R_PILL)
                  .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                  .margin({ right: Theme.G_XS, bottom: Theme.G_XS })
                  .onClick(() => {
                    this.selectAllUnambiguous();
                  })

                if (this.batchSelections.length > 0) {
                  Text('清空已选')
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.TEXT_DIM)
                    .backgroundColor(Theme.CARD_HI)
                    .border({ width: 1, color: Theme.STROKE })
                    .borderRadius(Theme.R_PILL)
                    .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                    .margin({ bottom: Theme.G_XS })
                    .onClick(() => {
                      this.batchSelections = [];
                      this.batchSkipStats = lcEmptySkipStats();
                      this.batchConfirmOpen = false;
                    })
                }
              }
              .width('100%')

              Text('一键选择会自动跳过已有本地版、多版本剪辑或多分组的影片；你可随时在下方逐一修订。')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_FAINT)
                .width('100%')
            }

            if (this.batchSkipStats.applied) {
              Text(`本次一键选择：已选 ${this.batchSkipStats.selectedCount} 份文件 · 跳过已有本地 ${this.batchSkipStats.alreadyLocal} 部 · 跳过多版/多分组 ${this.batchSkipStats.ambiguous} 部${this.batchSkipStats.limitReached > 0 ? ` · 超上限跳过 ${this.batchSkipStats.limitReached} 部` : ''}`)
                .fontSize(Theme.T_META)
                .fontColor(Theme.GOLD)
                .width('100%')
            }

            Text(this.batchSummaryText())
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT)
              .width('100%')
          }
          .width('100%')
          .padding(Theme.G_S)
          .backgroundColor(Theme.BG_RAISED)
          .borderRadius(Theme.RADIUS)
          .border({ width: 1, color: Theme.STROKE })

          if (this.batchItems.length === 0 && !this.batchLoading) {
            Text('当前查询下没有可保存到所选片库的候选作品。')
              .fontSize(Theme.T_META)
              .fontColor(Theme.TEXT_FAINT)
              .width('100%')
              .padding(Theme.G_S)
              .backgroundColor(Theme.BG_RAISED)
              .borderRadius(Theme.RADIUS)
          } else {
            Column({ space: Theme.G_XS }) {
              ForEach(
                this.batchItems,
                (item: LocalCopyBatchItem) => {
                  Column({ space: Theme.G_XS }) {
                    Row({ space: Theme.G_XS }) {
                      Text(lcBatchItemLabel(item))
                        .fontSize(Theme.T_BODY)
                        .fontWeight(FontWeight.Medium)
                        .fontColor(Theme.TEXT)
                        .maxLines(1)
                        .textOverflow({ overflow: TextOverflow.Ellipsis })
                        .layoutWeight(1)
                        .onClick(() => {
                          this.openItemDetail(lcBatchItemId(item));
                        })

                      if (item.has_local === true) {
                        Text('已有本地版')
                          .fontSize(10)
                          .fontColor(Theme.GOLD)
                          .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.16))
                          .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                          .borderRadius(Theme.R_PILL)
                      }
                    }
                    .width('100%')
                    .alignItems(VerticalAlign.Center)

                    if (item.has_local !== true && lcUnambiguousSources(item, this.batchTargetKey, this.targets.length > 0).length === 0) {
                      Text('含多版本剪辑或多分组，请按需手动勾选具体文件')
                        .fontSize(Theme.T_META)
                        .fontColor(Theme.TEXT_FAINT)
                        .width('100%')
                    }

                    ForEach(
                      lcBatchItemSources(item),
                      (src: LocalCopySource) => {
                        Row({ space: Theme.G_XS }) {
                          Text(this.isBatchSourceSelected(lcSourceId(src)) ? '✓' : '○')
                            .fontSize(Theme.T_META)
                            .fontColor(this.isBatchSourceSelected(lcSourceId(src)) ? Theme.ON_ACCENT : Theme.TEXT_DIM)
                            .width(20)
                            .height(20)
                            .textAlign(TextAlign.Center)
                            .borderRadius(10)
                            .backgroundColor(this.isBatchSourceSelected(lcSourceId(src)) ? Theme.ACCENT : Theme.CARD)
                            .border({
                              width: 1,
                              color: this.isBatchSourceSelected(lcSourceId(src)) ? Theme.ACCENT : Theme.STROKE_HI
                            })

                          Column({ space: 2 }) {
                            Text(lcSourceDisplayTitle(src))
                              .fontSize(Theme.T_META)
                              .fontWeight(FontWeight.Medium)
                              .fontColor(Theme.TEXT)
                              .maxLines(1)
                              .textOverflow({ overflow: TextOverflow.Ellipsis })
                              .width('100%')
                            if (lcSourceFilename(src).length > 0 && lcSourceFilename(src) !== lcSourceDisplayTitle(src)) {
                              Text(lcSourceFilename(src))
                                .fontSize(10)
                                .fontColor(Theme.TEXT_DIM)
                                .maxLines(1)
                                .textOverflow({ overflow: TextOverflow.Ellipsis })
                                .width('100%')
                            }
                            Text(`${lcSourceSize(src) > 0 ? sizeText(lcSourceSize(src)) : '大小未知'}${src.definition ? ` · ${src.definition}` : ''}${lcSourceLibraryName(src).length > 0 ? ` · ${lcSourceLibraryName(src)}` : ''}`)
                              .fontSize(10)
                              .fontColor(Theme.TEXT_FAINT)
                              .maxLines(1)
                              .textOverflow({ overflow: TextOverflow.Ellipsis })
                              .width('100%')
                          }
                          .alignItems(HorizontalAlign.Start)
                          .layoutWeight(1)
                        }
                        .width('100%')
                        .padding({ left: 8, right: 8, top: 6, bottom: 6 })
                        .backgroundColor(this.isBatchSourceSelected(lcSourceId(src)) ? Theme.CARD_HI : Theme.CARD)
                        .borderRadius(Theme.RADIUS)
                        .border({
                          width: 1,
                          color: this.isBatchSourceSelected(lcSourceId(src)) ? Theme.accentAlpha(0.45) : Theme.STROKE
                        })
                        .alignItems(VerticalAlign.Center)
                        .onClick(() => {
                          this.toggleBatchSource(item, src);
                        })
                      },
                      (src: LocalCopySource) => `bsrc-${lcBatchItemId(item)}-${lcSourceId(src)}-${this.isBatchSourceSelected(lcSourceId(src)) ? 1 : 0}-${this.themeEpoch}`
                    )
                  }
                  .width('100%')
                  .padding(Theme.G_S)
                  .backgroundColor(Theme.BG_RAISED)
                  .borderRadius(Theme.RADIUS)
                  .border({ width: 1, color: Theme.STROKE })
                },
                (item: LocalCopyBatchItem, idx: number) => `bitem-${idx}-${lcBatchItemId(item)}-${this.batchSelections.length}-${this.themeEpoch}`
              )
            }
            .width('100%')

            if (this.batchHasMore) {
              Text(this.batchLoadingMore ? '加载中…' : '加载更多候选作品')
                .fontSize(Theme.T_META)
                .fontColor(Theme.ACCENT_INK)
                .width('100%')
                .textAlign(TextAlign.Center)
                .padding({ top: Theme.G_S, bottom: Theme.G_S })
                .backgroundColor(Theme.BG_RAISED)
                .borderRadius(Theme.RADIUS)
                .border({ width: 1, color: Theme.STROKE })
                .opacity(this.isBusy() ? 0.5 : 1)
                .onClick(() => {
                  if (!this.isBusy()) {
                    this.queryBatch(this.batchItems.length, true);
                  }
                })
            }
          }

          if (this.canManage && this.batchSelections.length > 0) {
            if (this.batchConfirmOpen) {
              Column({ space: Theme.G_XS }) {
                Text('末次确认：提交批量本地保存')
                  .fontSize(Theme.T_BODY)
                  .fontWeight(FontWeight.Medium)
                  .fontColor(Theme.TEXT)
                  .width('100%')
                Text(`目标片库：${lcFindTargetName(this.targets, this.batchTargetKey)}`)
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                Text(`总文件数：${this.batchSummary().fileCount} 份（上限 ${this.maxChoices} 份，涉及 ${this.batchSummary().itemCount} 部影片）`)
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                Text(`当前已加载范围未选/跳过影片：${this.batchSummary().unselectedItemCount} 部${this.batchHasMore ? '（尚有未加载候选，仅提交本次勾选）' : ''}`)
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                Text(`已知大小：${this.batchSummary().knownBytes > 0 ? sizeText(this.batchSummary().knownBytes) : '0 B'} · 未知大小文件：${this.batchSummary().unknownCount} 份`)
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_DIM)
                  .width('100%')
                Text('仅提交本次明确勾选的来源与唯一目标片库；原片保留；网盘片源会消耗服务端网盘流量，不会下载到此设备。已提交不等于已保存。')
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.GOLD)
                  .width('100%')

                Row({ space: Theme.G_S }) {
                  Text('返回修订')
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.TEXT_DIM)
                    .layoutWeight(1)
                    .textAlign(TextAlign.Center)
                    .padding({ top: 9, bottom: 9 })
                    .backgroundColor(Theme.CARD)
                    .border({ width: 1, color: Theme.STROKE })
                    .borderRadius(Theme.R_PILL)
                    .onClick(() => {
                      if (!this.isBusy()) {
                        this.batchConfirmOpen = false;
                      }
                    })

                  Text(this.actingKey === 'batch:submit' ? '提交中…' : '确认提交保存')
                    .fontSize(Theme.T_META)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.ON_ACCENT)
                    .layoutWeight(1)
                    .textAlign(TextAlign.Center)
                    .padding({ top: 9, bottom: 9 })
                    .linearGradient(Theme.ctaGradient())
                    .borderRadius(Theme.R_PILL)
                    .opacity(this.isBusy() ? 0.55 : 1)
                    .onClick(() => {
                      this.submitBatchSelection();
                    })
                }
                .width('100%')
                .padding({ top: 4 })
              }
              .width('100%')
              .padding(Theme.G_S)
              .backgroundColor(Theme.CARD_HI)
              .borderRadius(Theme.RADIUS)
              .border({ width: 1, color: Theme.accentAlpha(0.48) })
            } else {
              Text(`下一步：末次核对并提交 (${this.batchSelections.length} 份文件)`)
                .fontSize(Theme.T_BODY)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ON_ACCENT)
                .width('100%')
                .textAlign(TextAlign.Center)
                .padding({ top: 10, bottom: 10 })
                .linearGradient(Theme.ctaGradient())
                .borderRadius(Theme.R_PILL)
                .onClick(() => {
                  this.batchConfirmOpen = true;
                })
            }
          }
        }
      }
    }
    .width('100%')
  }

  build() {
    Column() {
      if (this.isAdminNow) {
        Column({ space: Theme.G_S }) {
          if (!this.standalone) {
            Row({ space: Theme.G_S }) {
              Column({ space: 2 }) {
                Row({ space: Theme.G_XS }) {
                  Text('本地保存')
                    .fontSize(Theme.T_BODY)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(Theme.TEXT)
                    .maxLines(1)
                    .textOverflow({ overflow: TextOverflow.Ellipsis })

                  Text('管理员')
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.ACCENT_INK)
                    .backgroundColor(Theme.ACCENT_SOFT)
                    .padding({ left: 6, right: 6, top: 2, bottom: 2 })
                    .borderRadius(Theme.R_PILL)
                }
                .alignItems(VerticalAlign.Center)

                Text('存到 AVera 所在电脑或 NAS 的片库（与下载到此设备离线区分）')
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.TEXT_DIM)
                  .maxLines(2)
                  .textOverflow({ overflow: TextOverflow.Ellipsis })
              }
              .alignItems(HorizontalAlign.Start)
              .layoutWeight(1)

              Text(this.expanded ? '收起 ▲' : '展开 ▼')
                .fontSize(Theme.T_META)
                .fontColor(Theme.ACCENT_INK)
            }
            .width('100%')
            .alignItems(VerticalAlign.Center)
            .onClick(() => {
              this.onToggleExpand();
            })
          }

          if (this.standalone || this.expanded) {
            if (!this.standalone) {
              Divider().color(Theme.STROKE).strokeWidth(1)
            } else {
              Text('网盘 → NAS 或电脑片库 · 保留网盘原件')
                .fontSize(Theme.T_META)
                .fontColor(Theme.TEXT_DIM)
                .width('100%')
            }

            Row({ space: Theme.G_S }) {
              Column({ space: 2 }) {
                if (this.legacyUnsupported) {
                  Text('当前服务端暂不支持本地保存管理')
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.GOLD)
                } else if (this.loadedOnce) {
                  Text(this.canManage
                    ? `进行中 ${this.countActive} · 待处理 ${this.countAttention} · 已完成 ${this.countReady}`
                    : '当前账号无本地保存管理权限')
                    .fontSize(Theme.T_META)
                    .fontWeight(FontWeight.Medium)
                    .fontColor(this.canManage ? Theme.ACCENT_INK : Theme.GOLD)
                } else {
                  Text(this.loading ? '正在连接服务端…' : '尚未加载本地保存状态')
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.TEXT_DIM)
                }

                if (this.lastLoadedAt > 0) {
                  Text(`最近刷新：${lcFormatUnixTime(this.lastLoadedAt)}`)
                    .fontSize(Theme.T_META)
                    .fontColor(Theme.TEXT_FAINT)
                }
              }
              .alignItems(HorizontalAlign.Start)
              .layoutWeight(1)

              Text(this.loading ? '刷新中…' : '刷新')
                .fontSize(Theme.T_META)
                .fontWeight(FontWeight.Medium)
                .fontColor(Theme.ACCENT_INK)
                .backgroundColor(Theme.ACCENT_SOFT)
                .border({ width: 1, color: Theme.accentAlpha(0.35) })
                .borderRadius(Theme.R_PILL)
                .padding({ left: 10, right: 10, top: 5, bottom: 5 })
                .opacity(this.isBusy() ? 0.5 : 1)
                .onClick(() => {
                  if (!this.isBusy()) {
                    if (this.activeMode === 'jobs') {
                      this.loadJobs(0, false, false, true);
                    } else if (!this.targetsLoaded || this.targets.length === 0) {
                      this.loadBatchTargets();
                    } else if (this.batchQueriedOnce) {
                      this.queryBatch(0, false, true);
                    } else {
                      this.loadBatchTargets();
                    }
                  }
                })
            }
            .width('100%')
            .alignItems(VerticalAlign.Center)

            if (this.errorText.length > 0) {
              Text(this.errorText)
                .fontSize(Theme.T_META)
                .fontColor(Theme.DANGER)
                .width('100%')
                .padding(Theme.G_S)
                .backgroundColor(Theme.alphaOf(Theme.DANGER, 0.14))
                .borderRadius(Theme.RADIUS)
                .border({ width: 1, color: Theme.alphaOf(Theme.DANGER, 0.35) })
            }

            if (this.noticeText.length > 0) {
              Text(this.noticeText)
                .fontSize(Theme.T_META)
                .fontColor(Theme.ACCENT_INK)
                .width('100%')
                .padding(Theme.G_S)
                .backgroundColor(Theme.ACCENT_SOFT)
                .borderRadius(Theme.RADIUS)
                .border({ width: 1, color: Theme.accentAlpha(0.32) })
            }

            if (!this.legacyUnsupported) {
              if (this.targetsLoaded && this.targets.length === 0) {
                Text('当前未启用接收副本的本地片库，暂不可新建保存；已有任务与历史记录仍可正常查看和管理。请前往「片源设置」开启接收副本。')
                  .fontSize(Theme.T_META)
                  .fontColor(Theme.GOLD)
                  .width('100%')
                  .padding(Theme.G_S)
                  .backgroundColor(Theme.alphaOf(Theme.GOLD, 0.12))
                  .borderRadius(Theme.RADIUS)
                  .border({ width: 1, color: Theme.alphaOf(Theme.GOLD, 0.30) })
              }

              Row({ space: Theme.G_XS }) {
                Text('保存任务')
                  .fontSize(Theme.T_META)
                  .fontWeight(this.activeMode === 'jobs' ? FontWeight.Medium : FontWeight.Normal)
                  .fontColor(this.activeMode === 'jobs' ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                  .layoutWeight(1)
                  .textAlign(TextAlign.Center)
                  .padding({ top: 7, bottom: 7 })
                  .backgroundColor(this.activeMode === 'jobs' ? Theme.ACCENT_SOFT : Theme.BG_RAISED)
                  .border({ width: 1, color: this.activeMode === 'jobs' ? Theme.accentAlpha(0.45) : Theme.STROKE })
                  .borderRadius(Theme.R_PILL)
                  .onClick(() => {
                    this.switchMode('jobs');
                  })

                Text('按演员/作品批量保存')
                  .fontSize(Theme.T_META)
                  .fontWeight(this.activeMode === 'batch' ? FontWeight.Medium : FontWeight.Normal)
                  .fontColor(this.activeMode === 'batch' ? Theme.ACCENT_INK : Theme.TEXT_DIM)
                  .layoutWeight(1)
                  .textAlign(TextAlign.Center)
                  .padding({ top: 7, bottom: 7 })
                  .backgroundColor(this.activeMode === 'batch' ? Theme.ACCENT_SOFT : Theme.BG_RAISED)
                  .border({ width: 1, color: this.activeMode === 'batch' ? Theme.accentAlpha(0.45) : Theme.STROKE })
                  .borderRadius(Theme.R_PILL)
                  .onClick(() => {
                    this.switchMode('batch');
                  })
              }
              .width('100%')

              if (this.activeMode === 'jobs') {
                this.renderJobsPanel()
              } else {
                this.renderBatchPanel()
              }
            }
          }
        }
        .width('100%')
        .padding(Theme.G_M)
        .backgroundColor(Theme.CARD)
        .borderRadius(Theme.R_CARD)
        .border({ width: 1, color: Theme.STROKE })
      }
    }
    .width('100%')
    .onVisibleAreaChange([0.0, 1.0], (isVisible: boolean, ratio: number) => {
      const nextVis: boolean = isVisible && ratio > 0;
      const becameVisible: boolean = nextVis && !this.areaVisible;
      this.areaVisible = nextVis;
      if (this.standalone) {
        return;
      }
      if (!this.areaVisible) {
        this.stopPoll();
      } else {
        this.syncIdentity();
        if (this.expanded && this.isAdminNow && !this.isBusy()) {
          const nowSec: number = Math.floor(Date.now() / 1000);
          if (becameVisible && nowSec - this.lastLoadedAt >= RETURN_REFRESH_GAP_SEC) {
            this.refreshCurrentWorkflow();
            return;
          }
          if (this.activeMode === 'jobs') {
            this.schedulePoll();
          }
        }
      }
    })
  }
}
