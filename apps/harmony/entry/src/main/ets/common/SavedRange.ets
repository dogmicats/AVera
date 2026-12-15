import { httpPost, HttpError } from './Http';
import { AccountSession, Store } from './Store';

export const RANGE_KIND_CHAPTER: string = 'chapter';
export const RANGE_KIND_SEGMENT: string = 'segment';

export interface SaveBookmarkBody {
  kind: string;
  source_id: number;
  start_ms: number;
  end_ms: number;
}

export interface SaveBookmarkOutcome {
  ok: boolean;
  aborted: boolean;
  created: boolean;
  id: number;
  playlistId: number;
  name: string;
  kind: string;
  sourceId: number;
  ms: number;
  endMs: number;
  statusCode: number;
  needRefresh: boolean;
  canRetry: boolean;
  message: string;
}

function asTrimmedStr(v: Object | undefined | null): string {
  return typeof v === 'string' ? (v as string).trim() : '';
}

function asSafeInt(v: Object | undefined | null): number {
  if (typeof v === 'number' && Number.isSafeInteger(v)) {
    return v;
  }
  return -1;
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : `${n}`;
}

export function hasSavedRangeSession(): boolean {
  return Store.I.ready && Store.I.user.trim().length > 0 && Store.I.token.trim().length > 0;
}

/** 将形如 f123 的版本键解析为正整数 source_id；非法格式一律返回 0。 */
export function parseSourceId(fileKey: string): number {
  const clean: string = fileKey.trim();
  if (!/^f[1-9]\d*$/.test(clean)) {
    return 0;
  }
  const id: number = Number(clean.substring(1));
  return Number.isSafeInteger(id) && id > 0 ? id : 0;
}

export function isValidRange(startMs: number, endMs: number): boolean {
  return Number.isSafeInteger(startMs) && Number.isSafeInteger(endMs) && startMs >= 0 && endMs > startMs;
}

export function formatRangeClock(ms: number): string {
  const sec: number = isFinite(ms) && ms > 0 ? Math.floor(ms / 1000) : 0;
  const h: number = Math.floor(sec / 3600);
  const m: number = Math.floor((sec % 3600) / 60);
  const s: number = sec % 60;
  return h > 0 ? `${h}:${pad2(m)}:${pad2(s)}` : `${pad2(m)}:${pad2(s)}`;
}

export function formatRangeSpan(startMs: number, endMs: number): string {
  return `${formatRangeClock(startMs)} - ${formatRangeClock(endMs)}`;
}

/** 解析 MM:SS 或 HH:MM:SS 为整数毫秒；非法返回 -1。 */
export function parseClockToMs(raw: string): number {
  const text: string = raw.trim().replace(/：/g, ':');
  if (text.length === 0) {
    return -1;
  }
  const parts: string[] = text.split(':');
  if (parts.length !== 2 && parts.length !== 3) {
    return -1;
  }
  const nums: number[] = [];
  for (let i: number = 0; i < parts.length; i++) {
    const p: string = parts[i].trim();
    if (!/^\d+$/.test(p)) {
      return -1;
    }
    const n: number = Number(p);
    if (!Number.isSafeInteger(n) || n < 0) {
      return -1;
    }
    nums.push(n);
  }
  let totalSec: number = 0;
  if (nums.length === 2) {
    if (nums[1] >= 60) {
      return -1;
    }
    totalSec = nums[0] * 60 + nums[1];
  } else {
    if (nums[1] >= 60 || nums[2] >= 60) {
      return -1;
    }
    totalSec = nums[0] * 3600 + nums[1] * 60 + nums[2];
  }
  const ms: number = totalSec * 1000;
  return Number.isSafeInteger(ms) && ms >= 0 ? ms : -1;
}

export function bookmarkSuccessMessage(res: SaveBookmarkOutcome): string {
  const span: string = formatRangeSpan(res.ms, res.endMs);
  if (res.created) {
    return res.name.length > 0 ? `已收藏到「${res.name}」（${span}）` : `已收藏（${span}）`;
  }
  return res.name.length > 0 ? `已在「${res.name}」收藏（${span}）` : `已收藏过该区间（${span}）`;
}

function emptyFail(
  message: string,
  statusCode: number = 0,
  needRefresh: boolean = false,
  canRetry: boolean = true,
  aborted: boolean = false
): SaveBookmarkOutcome {
  const out: SaveBookmarkOutcome = {
    ok: false,
    aborted: aborted,
    created: false,
    id: 0,
    playlistId: 0,
    name: '',
    kind: '',
    sourceId: 0,
    ms: 0,
    endMs: 0,
    statusCode: statusCode,
    needRefresh: needRefresh,
    canRetry: canRetry,
    message: message
  };
  return out;
}

function extractErrorDetail(raw: string): string {
  const trimmed: string = raw.trim();
  if (trimmed.length === 0 || !trimmed.startsWith('{')) {
    return '';
  }
  try {
    const obj: Record<string, Object> = JSON.parse(trimmed) as Record<string, Object>;
    if (obj === undefined || obj === null) {
      return '';
    }
    const msg: string = asTrimmedStr(obj['message']);
    if (msg.length > 0) {
      return msg;
    }
    return asTrimmedStr(obj['detail']);
  } catch (_) {
    return '';
  }
}

export function mapChapterTargetError(err: Object): string {
  if (err instanceof HttpError) {
    if (err.code === 401) {
      return '登录状态已失效，请重新登录后再试。';
    }
    if (err.code === 403) {
      return '当前账号无权查询或收藏该片章节，请核对账号权限。';
    }
    if (err.code === 409) {
      return '版本或章节信息已变化，请刷新页面并核对后再试。';
    }
    if (err.code === 404 || err.code === 405 || err.code === 501) {
      return '当前服务暂不支持章节定位，或影片已变更，请刷新核对。';
    }
    if (err.code === 408 || err.code === 504) {
      return '查询原版本超时，请检查网络后重试。';
    }
    if (err.code === 429) {
      return '操作过于频繁，请稍后重试。';
    }
    if (err.code >= 500) {
      return '服务端暂时异常，请稍后重试或刷新核对。';
    }
  }
  return '暂时无法确认章节原版本，请检查网络后重试。';
}

export function isRefreshError(err: Object): boolean {
  return err instanceof HttpError && (err.code === 409 || err.code === 404);
}

export function isAuthError(err: Object): boolean {
  return err instanceof HttpError && (err.code === 401 || err.code === 403);
}

export async function saveMemoryBookmark(
  itemId: number,
  kind: string,
  sourceId: number,
  startMs: number,
  endMs: number,
  boundSession?: AccountSession
): Promise<SaveBookmarkOutcome> {
  if (!hasSavedRangeSession()) {
    return emptyFail('请先登录有效账号后再收藏。', 401, false, false);
  }
  if (!Number.isSafeInteger(itemId) || itemId <= 0) {
    return emptyFail('影片信息未就绪，请刷新后重试。', 0, true, false);
  }
  if (kind !== RANGE_KIND_CHAPTER && kind !== RANGE_KIND_SEGMENT) {
    return emptyFail('收藏类型无效。', 0, false, false);
  }
  if (!Number.isSafeInteger(sourceId) || sourceId <= 0) {
    return emptyFail('未确认具体播放版本，请先选择可用版本。', 0, false, false);
  }
  if (!isValidRange(startMs, endMs)) {
    return emptyFail('起止时刻无效，终点须晚于起点。', 0, false, false);
  }
  const session: AccountSession = boundSession !== undefined ? boundSession : Store.I.captureSession();
  if (!Store.I.isSessionCurrent(session)) {
    return emptyFail('', 0, false, false, true);
  }
  const body: SaveBookmarkBody = {
    kind: kind,
    source_id: sourceId,
    start_ms: startMs,
    end_ms: endMs
  };
  try {
    const raw: string = await httpPost(
      `${Store.I.user}/api/v1/memories/${itemId}/bookmarks`,
      Store.I.token,
      JSON.stringify(body),
      15000
    );
    if (!Store.I.isSessionCurrent(session) || !hasSavedRangeSession()) {
      return emptyFail('', 0, false, false, true);
    }
    const obj: Record<string, Object> = JSON.parse(raw) as Record<string, Object>;
    if (obj === undefined || obj === null || obj['ok'] !== true) {
      return emptyFail('服务端未确认收藏结果，请刷新并核对后再试。', 0, true, true);
    }
    const respId: number = asSafeInt(obj['id']);
    const respSourceId: number = asSafeInt(obj['source_id']);
    const respMs: number = asSafeInt(obj['ms']);
    const respEndMs: number = asSafeInt(obj['end_ms']);
    const respPlaylistId: number = asSafeInt(obj['playlist_id']);
    const respKind: string = asTrimmedStr(obj['kind']);
    const respName: string = asTrimmedStr(obj['name']);
    const createdFlag: boolean = obj['created'] === true;
    const validCreated: boolean = typeof obj['created'] === 'boolean';
    if (!validCreated || respId <= 0 || respPlaylistId <= 0 || respSourceId !== sourceId ||
      respMs !== startMs || respEndMs !== endMs ||
      respKind !== kind) {
      return emptyFail('服务端返回数据不完整，请刷新并核对后再试。', 0, true, true);
    }
    const out: SaveBookmarkOutcome = {
      ok: true,
      aborted: false,
      created: createdFlag,
      id: respId,
      playlistId: respPlaylistId,
      name: respName,
      kind: respKind,
      sourceId: respSourceId,
      ms: respMs,
      endMs: respEndMs,
      statusCode: 200,
      needRefresh: false,
      canRetry: false,
      message: ''
    };
    out.message = bookmarkSuccessMessage(out);
    return out;
  } catch (err) {
    if (!Store.I.isSessionCurrent(session)) {
      return emptyFail('', 0, false, false, true);
    }
    if (err instanceof HttpError) {
      if (err.code === 401) {
        return emptyFail('登录状态已失效，请重新登录后再试。', 401, false, false);
      }
      if (err.code === 403) {
        return emptyFail('当前账号无权收藏该片段，请核对账号权限。', 403, false, false);
      }
      if (err.code === 409) {
        if (err.message.includes('文件与库中的版本不一致')) {
          return emptyFail('文件已变化，请在管理片源中重新扫描片库，再确认收藏位置。', 409, true, false);
        }
        if (err.message.includes('超出了所选版本')) {
          return emptyFail('所选区间超出影片时长，请核对版本和终点。', 409, false, true);
        }
        return emptyFail('版本或章节已变更，请刷新并核对后再试。', 409, true, false);
      }
      if (err.code === 404 || err.code === 405 || err.code === 501) {
        return emptyFail('目标文件或服务接口不可用，请刷新核对。', err.code, true, false);
      }
      if (err.code === 400 || err.code === 422) {
        const detail: string = extractErrorDetail(err.message);
        return emptyFail(detail.length > 0 ? `${detail}，请核对后重试。` : '起止时刻或版本信息无效，请核对后重试。', err.code, false, true);
      }
      if (err.code === 408 || err.code === 504) {
        return emptyFail('收藏请求超时，请检查网络后重试。', err.code, false, true);
      }
      if (err.code === 429) {
        return emptyFail('操作过于频繁，请稍后再试。', 429, false, true);
      }
      if (err.code >= 500) {
        return emptyFail('服务端暂时异常，请稍后重试。', err.code, false, true);
      }
    }
    return emptyFail('收藏失败，请检查网络后重试。', -1, false, true);
  }
}
