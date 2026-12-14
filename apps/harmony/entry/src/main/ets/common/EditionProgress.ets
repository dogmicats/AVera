import { ItemDetail, MediaFile, ResumeVersion } from './Types';

/** 与现有详情/播放口径一致：超过 5 秒才视为可续播；绝不用 finished 抹掉退出位置。 */
export const RESUME_MIN_SEC: number = 5;

export interface EditionPosition {
  /** 该版本可续播秒数（<= 5 归 0，表示从头开始）。 */
  position: number;
  /** 该版本记录时长（秒）。 */
  duration: number;
  /** 是否完播（仅透传，不用它抹零 position）。 */
  finished: boolean;
  /** 进度来源：version | matched | legacy_single | none。 */
  source: string;
  /** 版本展示标签（若服务端提供）。 */
  label: string;
}

export interface DetailPlayPlan {
  /** 已确定的目标 fileKey；空串表示无法确定或原版不可用，应弹版本抽屉。 */
  fileKey: string;
  /** 对应展示文件名。 */
  fileName: string;
  /** 目标版本自身的续播位置（秒）。 */
  position: number;
  /** 详情主按钮是否展示「继续播放 / 从头」。 */
  canResume: boolean;
  /** 是否需要弹出版本抽屉让用户选择。 */
  needPicker: boolean;
  /** 简短人话提示（仅在需要说明原因时非空）。 */
  hint: string;
}

export interface HistorySavePayload {
  metadata_id: number;
  position: number;
  duration: number;
  finished: boolean;
  file_key: string;
  client_ts_ms: number;
}

export function fileKeyOfId(id: number): string {
  const n: number = Math.trunc(id);
  return isFinite(n) && n > 0 ? `f${n}` : '';
}

export function fileBaseName(path: string): string {
  if (path.length === 0) {
    return '';
  }
  const slash: number = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
  return slash >= 0 ? path.substring(slash + 1) : path;
}

export function isFileOnline(file: MediaFile): boolean {
  return file.is_online !== false;
}

export function findMediaFile(files: MediaFile[], fileKey: string): MediaFile | undefined {
  const key: string = fileKey.trim();
  if (key.length === 0) {
    return undefined;
  }
  for (let i = 0; i < files.length; i++) {
    if (fileKeyOfId(files[i].id) === key) {
      return files[i];
    }
  }
  return undefined;
}

export function fileNameOfKey(files: MediaFile[], fileKey: string): string {
  const f: MediaFile | undefined = findMediaFile(files, fileKey);
  return f === undefined ? '' : fileBaseName(f.path);
}

export function isFilePlayable(files: MediaFile[], fileKey: string, offlineCached: boolean): boolean {
  const key: string = fileKey.trim();
  if (key.length === 0) {
    return false;
  }
  if (offlineCached) {
    return true;
  }
  const f: MediaFile | undefined = findMediaFile(files, key);
  if (f !== undefined) {
    return isFileOnline(f);
  }
  return false;
}

export function normalizeResumePos(pos: number): number {
  return isFinite(pos) && pos > RESUME_MIN_SEC ? pos : 0;
}

/**
 * 归一化续播归属状态，兼容未返回 resume_status 的老服务端：
 * - 新服务端直接沿用 matched / unmatched / unassigned；
 * - 老服务端无 resume_status 且无 resume_file_key 但顶层 position > 5 时按 unassigned 处理。
 */
export function normalizeResumeStatus(detail: ItemDetail): string {
  const raw: string = detail.resume_status === undefined || detail.resume_status === null
    ? '' : detail.resume_status.trim();
  if (raw === 'matched' || raw === 'unmatched' || raw === 'unassigned') {
    return raw;
  }
  const rk: string = detail.resume_file_key === undefined || detail.resume_file_key === null
    ? '' : detail.resume_file_key.trim();
  if (rk.length > 0) {
    if (detail.files.length === 0 || findMediaFile(detail.files, rk) !== undefined) {
      return 'matched';
    }
    return 'unmatched';
  }
  if (normalizeResumePos(detail.position) > 0) {
    return 'unassigned';
  }
  return '';
}

export function findResumeVersion(detail: ItemDetail, fileKey: string): ResumeVersion | undefined {
  const key: string = fileKey.trim();
  if (key.length === 0) {
    return undefined;
  }
  const list: ResumeVersion[] | undefined = detail.resume_versions;
  if (list === undefined || list === null) {
    return undefined;
  }
  for (let i = 0; i < list.length; i++) {
    const v: ResumeVersion = list[i];
    if (v.file_key.trim() === key) {
      return v;
    }
  }
  return undefined;
}

/**
 * 按 fileKey 取该版本自己的续播位置：
 * 1) 优先匹配 resume_versions 中同一 file_key 的独立记录；
 * 2) 顶层 position 仅在 resume_status === 'matched' 且 fileKey === resume_file_key 时可用；
 * 3) unmatched 绝不盲套；unassigned 老记录仅在单一来源（files.length === 1）时可继续；
 * 4) 绝不按番号或时长猜同版，绝不用 finished 抹掉 position。
 */
export function resolveEditionPosition(detail: ItemDetail, targetFileKey: string): EditionPosition {
  const key: string = targetFileKey.trim();
  const status: string = normalizeResumeStatus(detail);
  const resumeKey: string = detail.resume_file_key === undefined || detail.resume_file_key === null
    ? '' : detail.resume_file_key.trim();
  const resumeLabel: string = detail.resume_label === undefined || detail.resume_label === null
    ? '' : detail.resume_label;
  const topPos: number = normalizeResumePos(detail.position);

  const ver: ResumeVersion | undefined = findResumeVersion(detail, key);
  if (ver !== undefined) {
    // 刚点了从头播放，0 秒也是该版的有效新记录，不能再退回旧的顶层秒数。
    return {
      position: normalizeResumePos(ver.position),
      duration: ver.duration > 0 ? ver.duration : 0,
      finished: ver.finished === true,
      source: 'version',
      label: ver.label
    };
  }
  const matched: boolean = status === 'matched' && key.length > 0 && key === resumeKey;
  const single: boolean = status === 'unassigned' && detail.files.length === 1
    && key === fileKeyOfId(detail.files[0].id) && isFileOnline(detail.files[0]);
  if (matched || single) {
    return {
      position: topPos,
      duration: detail.duration > 0 ? detail.duration : 0,
      finished: detail.finished === true,
      source: matched ? 'matched' : 'legacy_single',
      label: resumeLabel
    };
  }
  return {
    position: 0,
    duration: 0,
    finished: false,
    source: 'none',
    label: ''
  };
}

/**
 * 在播切版本时的目标起播秒数解析：
 * - 新拉到的 detail 有效且命中目标版本自身记录时按它对号；
 * - 拉取失败/断网或服务端尚无该版记录时，只允许回退到本地**同一文件**已有进度或片头（0），
 *   绝不沿用上一版的进度。
 */
export function resolveSwitchTargetPosition(
  freshDetail: ItemDetail | undefined,
  targetFileKey: string,
  localSameFilePos: number
): number {
  const localNorm: number = normalizeResumePos(localSameFilePos);
  if (freshDetail === undefined) {
    return localNorm;
  }
  const ep: EditionPosition = resolveEditionPosition(freshDetail, targetFileKey);
  return ep.source === 'none' ? localNorm : ep.position;
}

function picker(hint: string): DetailPlayPlan {
  return { fileKey: '', fileName: '', position: 0, canResume: false, needPicker: true, hint: hint };
}

function playTarget(
  detail: ItemDetail,
  key: string,
  hasOffline: (key: string) => boolean,
  missing: string
): DetailPlayPlan {
  if (key.length === 0 || !isFilePlayable(detail.files, key, hasOffline(key))) {
    return picker(missing);
  }
  const pos: number = resolveEditionPosition(detail, key).position;
  return {
    fileKey: key, fileName: fileNameOfKey(detail.files, key), position: pos,
    canResume: pos > RESUME_MIN_SEC, needPicker: false, hint: ''
  };
}

/** 当前页手选 > 最近有进度的原版 > 已存默认 > 唯一来源。失联不自动改版。 */
export function resolveDetailPrimaryPlan(
  detail: ItemDetail,
  defaultKey: string,
  hasOffline: (key: string) => boolean,
  pickedHere: boolean = false
): DetailPlayPlan {
  const def: string = defaultKey.trim();
  const missing: string = '上次看的版本暂不可用，进度已保留。请选择这次要看的版本。';
  if (pickedHere && def.length > 0) {
    return playTarget(detail, def, hasOffline, missing);
  }
  const status: string = normalizeResumeStatus(detail);
  if (status === 'unmatched') {
    return picker(missing);
  }
  if (normalizeResumePos(detail.position) > 0) {
    if (status === 'matched') {
      const key: string = detail.resume_file_key === undefined ? '' : detail.resume_file_key.trim();
      return playTarget(detail, key, hasOffline, missing);
    }
    if (detail.files.length !== 1) {
      return picker('旧进度没有记录版本。请选择这次要看的版本，各版单独续看。');
    }
  }
  if (def.length > 0) {
    return playTarget(detail, def, hasOffline, '上次选的版本暂不可用，请重新选择。');
  }
  if (detail.files.length === 1) {
    return playTarget(detail, fileKeyOfId(detail.files[0].id), hasOffline,
      '片源暂不可用。请检查存储连接后重试，原进度已保留。');
  }
  return picker(detail.files.length === 0 ? '暂时找不到片源，请检查存储连接后重试。' : '');
}

/** 首页和观看历史只传作品；只有主动定位（截帧、章节、从头播）才传明确起点。 */
export function resolveAutoplayPlan(
  detail: ItemDetail,
  requestedKey: string,
  requestedName: string,
  explicitPos: number,
  defaultKey: string,
  hasOffline: (key: string) => boolean
): DetailPlayPlan {
  const key: string = requestedKey.trim();
  const plan: DetailPlayPlan = key.length > 0
    ? playTarget(detail, key, hasOffline, '指定版本暂不可用，请选择其他版本。原位置不会带过去。')
    : resolveDetailPrimaryPlan(detail, defaultKey, hasOffline);
  if (plan.needPicker) {
    return plan;
  }
  if (key.length > 0 && requestedName.length > 0) {
    plan.fileName = requestedName;
  }
  if (isFinite(explicitPos) && explicitPos >= 0) {
    plan.position = explicitPos;
    plan.canResume = explicitPos > RESUME_MIN_SEC;
  }
  return plan;
}

export function versionSheetNotice(detail: ItemDetail): string {
  if (detail.files.length <= 1) {
    return '';
  }
  const status: string = normalizeResumeStatus(detail);
  if (status === 'unmatched') {
    return '原记录版本不可用，此版本将从自己的记录或片头开始';
  }
  if (status === 'unassigned') {
    return '旧记录未绑定版本，此版本将从自己的记录或片头开始';
  }
  return '';
}

/** 过滤播放错误文案中的 URL、签名参数、凭据或原生技术错误。 */
export function sanitizePlayerError(raw: string): string {
  const lower: string = raw.toLowerCase();
  if (lower.indexOf('timeout') >= 0 || lower.indexOf('timed out') >= 0) {
    return '连接片源超时，请检查网络后重试。原进度已保留。';
  }
  return '播放失败，请检查片源或稍后重试。原进度已保留。';
}
