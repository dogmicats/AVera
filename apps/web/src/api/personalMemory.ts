import { transport } from '@/adapters/transport';

export type MemoryMomentStatus = 'matched' | 'offline' | 'unknown' | 'changed';
export interface MemoryCollection { id: number; name: string }
export interface MemoryComment { id: number; body: string; at: string }
export interface MemoryMoment {
  kind: 'pick' | 'annotation'; id: number; source_id: number; ms: number;
  record_key: string; body: string; url: string; at: string; label: string; status: MemoryMomentStatus;
}
export interface WorkMemory {
  item_id: number; number: string; title: string; poster: string; favorite: boolean; score: number;
  collections: MemoryCollection[]; comments: MemoryComment[]; moments: MemoryMoment[];
  moment_count: number; comment_count: number; updated_at: string; match?: string;
}
export interface WorkMemoryResponse { item: WorkMemory | null }
export interface WorkMemoriesListResponse { items: WorkMemory[]; total: number; next_offset: number | null }
export interface PlayMemoryPayload { kind: 'pick' | 'annotation'; id: number; source_id: number; ms: number }
export interface PlayMemoryResponse { ok: boolean; source_id?: number; ms?: number; reason?: string }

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
export const verifyMemoryPlay = (itemId: number, payload: PlayMemoryPayload, signal?: AbortSignal) =>
  requestJson<PlayMemoryResponse>('POST', `/api/v1/memories/${itemId}/play`, payload, signal);
