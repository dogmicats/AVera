import { withdrawShortLike } from '@/api/client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import type { AuthUser, ShortsItem } from '@/types/amane';

export const LIKED_SHORTS_META_KEY = 'avera.web.shorts.liked.v2';
export const MAX_LIKED_SHORTS = 120;
export const PREVIEW_LOCAL_SCOPE = 'preview';

const SCOPED_LIKED_SHORTS_PREFIX = 'avera.web.shorts.liked.v3.scope:';
const PREVIEW_LIKED_SHORTS_KEY = 'avera.web.shorts.liked.v3.preview';
const LEGACY_MATCH_WINDOW_MS = 2 * 60 * 1000;

type Moment = {meta_id: number; file_key?: string; start: number};
export function shortKey(it: Moment) {
  return JSON.stringify([it.meta_id, it.file_key || '', Math.round(it.start * 1000)]);
}

export interface LikedShortRecord {
  file_key?: string;
  canonical_key?: string;
  feedback_id?: number;
  meta_id: number;
  number: string;
  title: string;
  poster?: string;
  start: number;
  dur: number;
  liked_at: string;
}

export interface ServerLikedShortItem {
  meta_id: number;
  number: string;
  liked_at: string;
}

export interface ShortLikesScope {
  kind: 'account' | 'preview';
  scopeId: string;
  storageKey: string;
}

const scopeMutationVersions = new Map<string, number>();

function getScopeMutationVersion(storageKey: string): number {
  return scopeMutationVersions.get(storageKey) ?? 0;
}

function bumpScopeMutationVersion(storageKey: string): void {
  scopeMutationVersions.set(storageKey, getScopeMutationVersion(storageKey) + 1);
}

export function resolveShortLikesScope(
  authUser: AuthUser | null | undefined,
  isDemoMode = transport.isDemoMode(),
): ShortLikesScope | null {
  if (!authUser) return null;
  if (isDemoMode) {
    return {
      kind: 'preview',
      scopeId: PREVIEW_LOCAL_SCOPE,
      storageKey: PREVIEW_LIKED_SHORTS_KEY,
    };
  }
  const rawScope = typeof authUser.local_scope === 'string' ? authUser.local_scope.trim() : '';
  if (!rawScope) return null;
  return {
    kind: 'account',
    scopeId: rawScope,
    storageKey: `${SCOPED_LIKED_SHORTS_PREFIX}${encodeURIComponent(rawScope)}`,
  };
}

function normalizeLikedShortRecord(raw: unknown): LikedShortRecord | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Record<string, unknown>;
  const metaId = typeof r.meta_id === 'number' ? r.meta_id : Number(r.meta_id);
  if (!Number.isFinite(metaId) || metaId <= 0) return null;
  const number = typeof r.number === 'string' ? r.number : '';
  const title = typeof r.title === 'string' ? r.title : '';
  const poster = typeof r.poster === 'string' && r.poster ? r.poster : undefined;
  const start = typeof r.start === 'number' && Number.isFinite(r.start) ? r.start : 0;
  const dur = typeof r.dur === 'number' && Number.isFinite(r.dur) ? r.dur : 0;
  const likedAt = typeof r.liked_at === 'string' ? r.liked_at : '';
  return {
    meta_id: metaId,
    file_key: typeof r.file_key === 'string' && /^f[1-9][0-9]*$/.test(r.file_key) ? r.file_key : undefined,
    canonical_key: typeof r.canonical_key === 'string' ? r.canonical_key : undefined,
    feedback_id: typeof r.feedback_id === 'number' ? r.feedback_id : undefined,
    number,
    title,
    ...(poster ? { poster } : {}),
    start,
    dur,
    liked_at: likedAt,
  };
}

function dedupeAndCapRecords(records: LikedShortRecord[]): LikedShortRecord[] {
  const seen = new Set<string>();
  const out: LikedShortRecord[] = [];
  for (const rec of records) {
    if (seen.has(shortKey(rec))) continue;
    seen.add(shortKey(rec));
    out.push(rec);
    if (out.length >= MAX_LIKED_SHORTS) break;
  }
  return out;
}

export function hasSavedScopedShortLikes(scope: ShortLikesScope | null): boolean {
  if (!scope) return false;
  try {
    return localStorage.getItem(scope.storageKey) !== null;
  } catch {
    return false;
  }
}

export function readScopedShortLikes(scope: ShortLikesScope | null): LikedShortRecord[] {
  if (!scope) return [];
  try {
    const raw = localStorage.getItem(scope.storageKey);
    if (raw === null) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const normalized: LikedShortRecord[] = [];
    for (const item of parsed) {
      const rec = normalizeLikedShortRecord(item);
      if (rec) normalized.push(rec);
    }
    return dedupeAndCapRecords(normalized);
  } catch {
    return [];
  }
}

export function writeScopedShortLikes(
  scope: ShortLikesScope | null,
  records: LikedShortRecord[],
): boolean {
  if (!scope) return false;
  const capped = dedupeAndCapRecords(records);
  try {
    localStorage.setItem(scope.storageKey, JSON.stringify(capped));
    return true;
  } catch {
    return false;
  }
}

// Read-only access to legacy unowned storage; never mutate or upload legacy records.
export function readLegacyShortLikes(): LikedShortRecord[] {
  try {
    const raw = localStorage.getItem(LIKED_SHORTS_META_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const normalized: LikedShortRecord[] = [];
    for (const item of parsed) {
      const rec = normalizeLikedShortRecord(item);
      if (rec) normalized.push(rec);
    }
    return dedupeAndCapRecords(normalized);
  } catch {
    return [];
  }
}

function normalizeMediaNumber(value: unknown): string {
  return typeof value === 'string' ? value.trim().toUpperCase() : '';
}

function parseLikedTimestampMs(value: unknown): number | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const hasTimezone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(trimmed);
  const normalized =
    !hasTimezone && /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(trimmed)
      ? `${trimmed.replace(' ', 'T')}Z`
      : trimmed;
  const ms = Date.parse(normalized);
  return Number.isFinite(ms) ? ms : null;
}

export function matchLegacyShortLikes(
  legacyRecords: LikedShortRecord[],
  serverItems: ServerLikedShortItem[],
): LikedShortRecord[] {
  if (!legacyRecords.length || !serverItems.length) return [];

  const serverByMetaId = new Map<number, Array<{ normNumber: string; likedMs: number }>>();
  for (const item of serverItems) {
    if (!item || typeof item !== 'object') continue;
    const metaId = typeof item.meta_id === 'number' ? item.meta_id : Number(item.meta_id);
    if (!Number.isFinite(metaId) || metaId <= 0) continue;
    const normNumber = normalizeMediaNumber(item.number);
    if (!normNumber) continue;
    const likedMs = parseLikedTimestampMs(item.liked_at);
    if (likedMs === null) continue;
    const list = serverByMetaId.get(metaId);
    if (list) list.push({ normNumber, likedMs });
    else serverByMetaId.set(metaId, [{ normNumber, likedMs }]);
  }

  if (serverByMetaId.size === 0) return [];

  const matched: LikedShortRecord[] = [];
  for (const rec of legacyRecords) {
    const candidates = serverByMetaId.get(rec.meta_id);
    if (!candidates) continue;
    const legacyNumber = normalizeMediaNumber(rec.number);
    if (!legacyNumber) continue;
    const legacyMs = parseLikedTimestampMs(rec.liked_at);
    if (legacyMs === null) continue;

    const isMatch = candidates.some(
      (c) => c.normNumber === legacyNumber && Math.abs(legacyMs - c.likedMs) < LEGACY_MATCH_WINDOW_MS,
    );
    if (isMatch) {
      matched.push(rec);
    }
  }

  return dedupeAndCapRecords(matched);
}

async function fetchServerLikedShorts(signal?: AbortSignal): Promise<ServerLikedShortItem[] | null> {
  if (transport.isDemoMode()) return null;
  try {
    const payload = await transport.request<{ items?: ServerLikedShortItem[] }>(
      '/api/v1/shorts/liked', { signal },
    );
    return Array.isArray(payload.items) ? payload.items : null;
  } catch {
    return null;
  }
}

export interface UseScopedShortLikesOptions {
  enableMigration?: boolean;
}

export function useScopedShortLikes(options: UseScopedShortLikesOptions = {}) {
  const { enableMigration = true } = options;
  const { authUser, transportCfg, pushToast } = useApp();
  const isDemoMode = transportCfg.mode === 'demo' || transport.isDemoMode();

  const rawScope = useMemo(
    () => resolveShortLikesScope(authUser, isDemoMode),
    [authUser, isDemoMode],
  );
  const scopeKind = rawScope?.kind ?? null;
  const scopeId = rawScope?.scopeId ?? null;
  const storageKey = rawScope?.storageKey ?? null;

  const scope = useMemo<ShortLikesScope | null>(
    () => (scopeKind && scopeId && storageKey ? { kind: scopeKind, scopeId, storageKey } : null),
    [scopeKind, scopeId, storageKey],
  );

  const [state, setState] = useState<{ storageKey: string | null; records: LikedShortRecord[] }>(() => ({
    storageKey,
    records: readScopedShortLikes(scope),
  }));

  // Derive synchronously during render so switching accounts or logging out never flashes stale data.
  const records = useMemo(
    () => (state.storageKey === storageKey ? state.records : readScopedShortLikes(scope)),
    [scope, state.records, state.storageKey, storageKey],
  );

  const activeStorageKeyRef = useRef<string | null>(storageKey);
  activeStorageKeyRef.current = storageKey;
  const recordsRef = useRef<LikedShortRecord[]>(records);
  recordsRef.current = records;
  const requestSeqRef = useRef(0);

  useEffect(() => {
    const currentKey = scope?.storageKey ?? null;
    const seq = ++requestSeqRef.current;
    const initialRecords = readScopedShortLikes(scope);
    setState({ storageKey: currentKey, records: initialRecords });

    if (!enableMigration || !scope || scope.kind !== 'account') return;
    if (hasSavedScopedShortLikes(scope)) return;

    const legacyRecords = readLegacyShortLikes();
    if (legacyRecords.length === 0) return;

    const mutationVersionAtStart = getScopeMutationVersion(scope.storageKey);
    const controller = new AbortController();
    let cancelled = false;

    void (async () => {
      const serverItems = await fetchServerLikedShorts(controller.signal);
      if (cancelled || requestSeqRef.current !== seq) return;
      if (activeStorageKeyRef.current !== scope.storageKey) return;
      if (serverItems === null) return;

      if (getScopeMutationVersion(scope.storageKey) !== mutationVersionAtStart) return;
      if (hasSavedScopedShortLikes(scope)) return;

      const migrated = matchLegacyShortLikes(legacyRecords, serverItems);
      if (writeScopedShortLikes(scope, migrated)) {
        bumpScopeMutationVersion(scope.storageKey);
      }
      if (cancelled || requestSeqRef.current !== seq) return;
      if (activeStorageKeyRef.current !== scope.storageKey) return;
      setState({ storageKey: scope.storageKey, records: migrated });
    })();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [enableMigration, scope]);

  const likedIdSet = useMemo(() => new Set(records.map((r) => r.meta_id)), [records]);

  const isLiked = useCallback((item: Moment) => records.some(r => shortKey(r) === shortKey(item)), [records]);
  const withdraw = useCallback((item: LikedShortRecord) => {
    if (!item.feedback_id || !item.canonical_key) return;
    void withdrawShortLike(item.feedback_id, item.canonical_key).catch(() =>
      pushToast('本机已移出，推荐反馈未能撤回。', 'info'));
  }, [pushToast]);
  const linkReceipt = useCallback((item: ShortsItem, stamp: string, feedbackId: number) => {
    if (!feedbackId || !scope || activeStorageKeyRef.current !== scope.storageKey) return;
    const saved = recordsRef.current.find(r => shortKey(r) === shortKey(item) && r.liked_at === stamp);
    if (!saved) {
      if (item.canonical_key) void withdrawShortLike(feedbackId, item.canonical_key).catch(() =>
        pushToast('已移出本机记录，推荐反馈未能撤回。', 'info'));
      return;
    }
    const next = recordsRef.current.map(r => r === saved ? {...r, feedback_id:feedbackId} : r);
    writeScopedShortLikes(scope, next);
    recordsRef.current = next;
    setState({storageKey:scope.storageKey, records:next});
  }, [scope, pushToast]);

  const toggleLikeShort = useCallback(
    (item: ShortsItem, forceLike = false): { liked: boolean; changed: boolean; stamp?: string } => {
      if (!scope) return { liked: false, changed: false };
      const mid = item.meta_id;
      const base = recordsRef.current;
      const already = base.find(r => shortKey(r) === shortKey(item));
      if (forceLike && already) {
        return { liked: true, changed: false };
      }
      const removing = Boolean(already && !forceLike);
      const filtered = base.filter(r => r !== already);
      if (!removing) {
        filtered.unshift({
          meta_id: mid, file_key: item.file_key, canonical_key: item.canonical_key,
          number: item.number,
          title: item.title,
          poster: item.cover || item.thumb || item.poster,
          start: item.start,
          dur: item.dur,
          liked_at: new Date().toISOString(),
        });
      }
      const next = dedupeAndCapRecords(filtered);
      if (!writeScopedShortLikes(scope, next)) {
        pushToast('保存失败，请检查浏览器存储权限。', 'danger');
        return { liked: Boolean(already), changed: false };
      }
      if (removing && already) withdraw(already);
      bumpScopeMutationVersion(scope.storageKey);
      recordsRef.current = next;
      setState({ storageKey: scope.storageKey, records: next });
      return { liked: !removing, changed: true, stamp: next[0]?.liked_at };
    },
    [scope, pushToast, withdraw],
  );

  const removeLikedShort = useCallback(
    (item: LikedShortRecord): boolean => {
      if (!scope) return false;
      const base = recordsRef.current;
      const next = base.filter(r => shortKey(r) !== shortKey(item));
      if (!writeScopedShortLikes(scope, next)) {
        return false;
      }
      bumpScopeMutationVersion(scope.storageKey);
      recordsRef.current = next;
      setState({ storageKey: scope.storageKey, records: next });
      withdraw(item);
      return true;
    },
    [scope, pushToast, withdraw],
  );

  return {
    scope,
    records,
    likedIdSet, linkReceipt,
    isLiked,
    toggleLikeShort,
    removeLikedShort,
  };
}
