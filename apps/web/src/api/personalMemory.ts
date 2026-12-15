import { transport } from '@/adapters/transport';

export type MemoryMomentStatus = 'matched' | 'offline' | 'unknown' | 'changed';
export type MemoryMomentKind = 'pick' | 'annotation' | 'segment' | 'chapter';
export type WorkMemoryMatchKind = 'comment' | 'list' | 'annotation' | 'chapter' | 'segment';
export type BookmarkKind = 'chapter' | 'segment';
export interface MemoryCollection { id: number; name: string }
export interface MemoryComment { id: number; body: string; at: string }
export interface MemoryMoment {
  kind: MemoryMomentKind; id: number; source_id: number; ms: number;
  end_ms?: number; playlist_id?: number; quick_save?: boolean;
  matched_text?: string; playlist_count?: number;
  record_key: string; body: string; url: string; at: string; label: string; status: MemoryMomentStatus;
}
export interface WorkMemory {
  item_id: number; number: string; title: string; poster: string; favorite: boolean; score: number;
  collections: MemoryCollection[]; comments: MemoryComment[]; moments: MemoryMoment[];
  moment_count: number; comment_count: number; updated_at: string; match?: string; match_kind?: WorkMemoryMatchKind; match_id?: number;
}
export interface WorkMemoryResponse { item: WorkMemory | null }
export interface WorkMemoriesListResponse { items: WorkMemory[]; total: number; next_offset: number | null }
export interface PlayMemoryPayload { kind: MemoryMomentKind; id: number; source_id: number; ms: number }
export interface PlayMemoryResponse { ok: boolean; source_id?: number; ms?: number; reason?: string }
export interface SaveBookmarkPayload { kind: BookmarkKind; source_id: number; start_ms: number; end_ms: number }
export interface SaveBookmarkResult {
  ok: true; created: boolean; id: number; playlist_id: number; name: string;
  kind: BookmarkKind; source_id: number; ms: number; end_ms: number;
}

export const PERSONAL_MEMORY_PAGE_SIZE = 12;
export const personalMemoryItemKey = (scope: string, itemId: number) => ['personal-memory', scope, 'item', itemId] as const;
export const personalMemoryListKey = (scope: string, q: string, offset: number) => ['personal-memory', scope, 'list', q, offset] as const;
export const momentKey = (m: MemoryMoment) => [m.kind, m.record_key, m.source_id, m.ms, m.id].join(':');
export const hasWorkMemory = (m: WorkMemory | null | undefined): m is WorkMemory =>
  Boolean(m && (m.favorite || m.score > 0 || m.collections.length || m.comments.length || m.moments.length || m.comment_count || m.moment_count));

export function formatMemoryMs(ms: number): string {
  const s0 = Number.isFinite(ms) ? Math.max(0, Math.floor(ms / 1000)) : 0;
  const h = Math.floor(s0 / 3600), m = Math.floor((s0 % 3600) / 60), s = s0 % 60;
  const p = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}
export function formatMemoryDate(at: string): string {
  const d = at ? new Date(at) : null;
  return d && Number.isFinite(d.getTime()) ? `${d.getFullYear()}.${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')}` : '';
}
const REASON_MAP: Record<string, string> = {
  offline: '原文件当前离线，已保留当时的记录。', changed: '片源版本已变动，不自动跳转，已保留记录。',
  unknown: '无法确认原版本位置，已保留当时的记录。', forbidden: '当前账号无权打开该片段。', unauthorized: '当前账号无权打开该片段。',
};
export const mapPlayFailureReason = (reason?: string) => (reason && REASON_MAP[reason]) || '暂无法定位到原播放位置，已保留这条记录。';

function requestJson<T>(method: 'GET' | 'POST', path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  return transport.request<T>(path, { method, signal, ...(body !== undefined ? { body: JSON.stringify(body) } : {}) });
}

export const fetchWorkMemory = (itemId: number, signal?: AbortSignal) =>
  requestJson<WorkMemoryResponse>('GET', `/api/v1/memories/${itemId}`, undefined, signal);
export const fetchWorkMemories = (q: string, offset: number, signal?: AbortSignal) =>
  requestJson<WorkMemoriesListResponse>('POST', '/api/v1/memories/search', { q: q.trim(), offset }, signal);
export function parseMemorySourceId(key?: string | null): number | null {
  if (!key || !/^f[1-9]\d*$/.test(key)) return null;
  const id = Number(key.slice(1));
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

export const verifyMemoryPlay = (itemId: number, payload: PlayMemoryPayload, signal?: AbortSignal) =>
  requestJson<PlayMemoryResponse>('POST', `/api/v1/memories/${itemId}/play`, payload, signal);
export function saveBookmark(itemId: number, payload: SaveBookmarkPayload, signal?: AbortSignal): Promise<SaveBookmarkResult> {
  if (!Number.isSafeInteger(itemId) || itemId < 1) {
    return Promise.reject(new Error('无效的影片标识'));
  }
  const { kind, source_id, start_ms, end_ms } = payload;
  if (
    (kind !== 'chapter' && kind !== 'segment') ||
    !Number.isSafeInteger(source_id) || source_id < 1 ||
    !Number.isSafeInteger(start_ms) || !Number.isSafeInteger(end_ms) ||
    start_ms < 0 || start_ms >= end_ms
  ) {
    return Promise.reject(new Error('无效的收藏版本或时间区间'));
  }
  return requestJson<SaveBookmarkResult>('POST', `/api/v1/memories/${itemId}/bookmarks`, { kind, source_id, start_ms, end_ms }, signal);
}
