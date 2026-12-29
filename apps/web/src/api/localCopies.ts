import { transport } from '@/adapters/transport';

export interface CopySource {
  source_id: number;
  kind: 'link' | 'mounted' | 'local' | 'provider';
  label: string;
  library_name: string;
  status_text: string;
  size_bytes: number;
  definition?: string;
  available: boolean;
  can_save: boolean;
  reason: string;
  needs_target?: boolean;
  choice: string;
  mount_choice?: string;
  target_keys: string[];
  // Only byte-confirmed pairs, not a guess from similar titles or durations.
  same_cut_ids: number[];
  filename?: string;
  source_title?: string;
  part_group?: number;
  part_number?: number;
  part_count?: number;
  method?: string;
}
export interface CopyTimingInfo {
  elapsed_ms?: number;
  prepare_ms?: number;
  receiving_ms?: number;
  verifying_ms?: number;
  transferring_ms?: number;
  checking_ms?: number;
  readback_ms?: number;
  probe_ms?: number;
  rename_ms?: number;
  fingerprint_ms?: number;
  db_wait_ms?: number;
  db_write_ms?: number;
  recheck_ms?: number;
  index_probe_ms?: number;
  indexing_ms?: number;
  waiting_review_ms?: number;
  observed_ms?: number;
  observed_bytes?: number;
  estimated?: boolean;
  gaps?: number;
}

export interface LocalCopyJob {
  timing?: CopyTimingInfo;
  checked_bytes?: number;
  outcome?: 'review' | 'local_check';
  job_id: string;
  item_id: number;
  source_id: number;
  label: string;
  title: string;
  target_name: string;
  state: 'queued' | 'copying' | 'checking' | 'indexing' | 'ready' | 'failed' | 'paused' | 'cancelled' | 'missing';
  generation?: number;
  can_cancel?: boolean;
  can_unlock?: boolean;
  cancel_pending?: boolean;
  remote_active?: boolean;
  method?: string;
  status_text: string;
  message: string;
  bytes_done: number;
  bytes_total: number;
  rate_bps?: number | null;
  eta_seconds?: number | null;
  can_retry: boolean;
  can_pause?: boolean;
  pausing?: boolean;
  resume_bytes?: number;
  can_discard?: boolean;
  can_forget?: boolean;
  phase?: string;
  rate_kind?: 'estimate' | 'measured' | 'waiting' | 'unchanged' | 'stale';
  verify_only?: boolean;
  updated_at?: string;
  local_source_id: number | null;
}
export type LocalCopyBucket = 'recent' | 'active' | 'attention' | 'ready';

export interface LocalCopyCounts {
  all: number;
  active: number;
  attention: number;
  ready: number;
}

export interface LocalCopyTarget {
  library_key: string;
  name: string;
}

export interface LocalCopyQueue {
  current: LocalCopyJob | null;
  waiting: number;
  next_titles: string[];
  review?: number;
  paused: number;
  failed: number;
}

export interface Copies {
  batch_history_supported?: boolean;
  item_id: number;
  sources: CopySource[];
  targets: LocalCopyTarget[];
  jobs: LocalCopyJob[];
  can_manage: boolean;
  counts?: LocalCopyCounts;
  queue?: LocalCopyQueue;
  has_more?: boolean;
}

export interface LocalCopyListParams {
  bucket?: LocalCopyBucket;
  offset?: number;
  q?: string;
}

export interface LocalCopyControlResult {
  accepted: string[];
  rejected: Array<{ job_id: string; message: string }>;
}

export interface BatchCopyActor {
  id: number;
  name: string;
  works: number;
}

export interface BatchCopySource extends CopySource {
  filename: string;
  library_key?: string;
  marks?: string[];
}

export interface BatchCopyItem {
  item_id: number;
  number: string;
  title: string;
  has_local: boolean;
  has_target_local?: boolean;
  sources: BatchCopySource[];
}

export interface BatchCopyPreview {
  actors: BatchCopyActor[];
  actor: { id: number; name: string } | null;
  targets: LocalCopyTarget[];
  items: BatchCopyItem[];
  matched: number;
  total: number;
  has_more: boolean;
  max_choices: number;
}

export interface BatchCopyPreviewParams {
  q?: string;
  actorId?: number;
  targetLibraryKey?: string;
  offset?: number;
}

export interface BatchCopySubmitItem {
  item_id: number;
  source_id: number;
  target_library_key: string;
  choice: string;
}

export interface BatchCopySubmitResult {
  submitted: number;
  existing: number;
  rejected: Array<{ source_id: number; message: string }>;
  jobs: LocalCopyJob[];
}

export const fetchLocalCopies = (itemId?: number) =>
  transport.request<Copies>('/api/v1/local-copies' + (itemId ? '?item_id=' + itemId : ''));

export const fetchLocalCopyList = (params: LocalCopyListParams = {}, signal?: AbortSignal) => {
  const qs = new URLSearchParams();
  if (params.bucket) qs.set('bucket', params.bucket);
  if (typeof params.offset === 'number' && Number.isFinite(params.offset) && params.offset > 0) {
    qs.set('offset', String(Math.floor(params.offset)));
  }
  const trimmed = typeof params.q === 'string' ? params.q.trim() : '';
  if (trimmed) qs.set('q', trimmed);
  const suffix = qs.toString();
  return transport.request<Copies>('/api/v1/local-copies' + (suffix ? '?' + suffix : ''), signal ? { signal } : undefined);
};

export const listCopyCandidates = (q: string) =>
  transport.request<{items: Array<{item_id: number; title: string; number: string}>}>(
    '/api/v1/local-copies/candidates?q=' + encodeURIComponent(q),
  );

export const requestLocalCopy = (item: number, from: CopySource, to: string, choice?: string) =>
  transport.request<LocalCopyJob>('/api/v1/local-copies', {
    method: 'POST',
    body: JSON.stringify({
      item_id: item,
      source_id: from.source_id,
      target_library_key: to,
      choice: typeof choice === 'string' && choice.trim() ? choice : from.choice,
    }),
  });

export const pauseLocalCopy = (job: string) =>
  transport.request<LocalCopyJob>('/api/v1/local-copies/' + encodeURIComponent(job) + '/pause', {
    method: 'POST',
    body: JSON.stringify({}),
  });

export const retryLocalCopy = (job: string) =>
  transport.request<LocalCopyJob>('/api/v1/local-copies/' + encodeURIComponent(job) + '/retry', {
    method: 'POST',
    body: JSON.stringify({}),
  });

export const cancelLocalCopy = (job: LocalCopyJob) => {
  if (!job.can_cancel || !job.generation) throw new Error('保存状态已变化，请刷新任务。');
  return transport.request<LocalCopyJob>('/api/v1/local-copies/' + encodeURIComponent(job.job_id)
    + '/cancel?generation=' + job.generation, { method: 'POST', body: JSON.stringify({ confirm: true }) });
};

export const unlockLocalCopy = (job: LocalCopyJob) => {
  if (!job.can_unlock || !job.generation) throw new Error('任务状态已变化，请刷新后核对。');
  return transport.request<LocalCopyJob>('/api/v1/local-copies/' + encodeURIComponent(job.job_id)
    + '/unlock?generation=' + job.generation, { method: 'POST', body: JSON.stringify({ confirm: true }) });
};

export const forgetLocalCopy = (job: LocalCopyJob) => {
  if (!job.can_forget || job.state !== 'missing' || !job.generation) throw new Error('记录已变化，请刷新后核对。');
  return transport.request<{ ok: boolean }>('/api/v1/local-copies/' + encodeURIComponent(job.job_id)
    + '/forget?generation=' + job.generation, { method: 'POST', body: JSON.stringify({ confirm: true }) });
};

export const discardLocalCopy = (job: string) =>
  transport.request<{ ok: boolean }>('/api/v1/local-copies/' + encodeURIComponent(job) + '/discard', {
    method: 'POST',
    body: JSON.stringify({}),
  });

export const controlLocalCopies = (action: 'pause' | 'retry', jobIds: string[]) =>
  transport.request<LocalCopyControlResult>('/api/v1/local-copies/control', {
    method: 'POST',
    body: JSON.stringify({ action, job_ids: jobIds }),
  });

export const fetchBatchCopyPreview = (params: BatchCopyPreviewParams, signal?: AbortSignal) => {
  const qs = new URLSearchParams();
  if (typeof params.actorId === 'number' && Number.isSafeInteger(params.actorId) && params.actorId > 0) {
    qs.set('actor_id', String(params.actorId));
  } else if (typeof params.q === 'string' && params.q.trim()) {
    qs.set('q', params.q.trim());
  }
  if (typeof params.targetLibraryKey === 'string' && params.targetLibraryKey.trim()) {
    qs.set('target_library_key', params.targetLibraryKey.trim());
  }
  if (typeof params.offset === 'number' && Number.isFinite(params.offset) && params.offset > 0) {
    qs.set('offset', String(Math.floor(params.offset)));
  }
  const suffix = qs.toString();
  return transport.request<BatchCopyPreview>(
    '/api/v1/local-copies/batch' + (suffix ? '?' + suffix : ''),
    signal ? { signal } : undefined,
  );
};

export interface LocalCopySpace {
  available_bytes: number | null;
}

export const checkLocalCopySpace = (targetLibraryKey: string, signal?: AbortSignal) =>
  transport.request<LocalCopySpace>('/api/v1/local-copies/space', {
    method: 'POST',
    body: JSON.stringify({ target_library_key: targetLibraryKey }),
    ...(signal ? { signal } : {}),
  });

export const submitBatchLocalCopies = (items: BatchCopySubmitItem[]) =>
  transport.request<BatchCopySubmitResult>('/api/v1/local-copies/batch', {
    method: 'POST',
    body: JSON.stringify({ items }),
  });

export interface ClearFailedLocalCopiesResult {
  ok: boolean;
  cleared: number;
}

export async function fetchFailedLocalCopyCount(signal?: AbortSignal): Promise<number> {
  try {
    const res = await transport.request<{
      items?: Array<{ state?: string }>;
      failed_local_copy_count?: number;
      queue?: { failed?: number };
    }>('/api/v1/local-copy/jobs', signal ? { signal } : undefined);
    if (typeof res?.failed_local_copy_count === 'number') {
      return Math.max(0, res.failed_local_copy_count);
    }
    if (typeof res?.queue?.failed === 'number') {
      return Math.max(0, res.queue.failed);
    }
    if (Array.isArray(res?.items)) {
      return res.items.filter((it) => it?.state === 'failed').length;
    }
  } catch {
    // Fallback to existing /api/v1/local-copies endpoint
  }
  try {
    const res = await fetchLocalCopyList({ bucket: 'attention' }, signal);
    if (typeof res?.queue?.failed === 'number') {
      return Math.max(0, res.queue.failed);
    }
    return (res?.jobs ?? []).filter((j) => j.state === 'failed').length;
  } catch {
    return 0;
  }
}

export async function clearFailedLocalCopies(): Promise<ClearFailedLocalCopiesResult> {
  for (const path of ['/api/v1/local-copy/jobs/clear-failed', '/api/v1/local-copies/clear-failed']) {
    try {
      const res = await transport.request<ClearFailedLocalCopiesResult>(path, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      return { ok: Boolean(res?.ok ?? true), cleared: Number(res?.cleared ?? 0) };
    } catch (err) {
      const status = (err as { status?: number })?.status;
      if (status !== 404 && status !== 405) {
        throw err;
      }
    }
  }
  const list = await fetchLocalCopyList({ bucket: 'attention' });
  const targets = (list?.jobs ?? []).filter(
    (j) => (j.state === 'failed' || j.state === 'cancelled') && j.can_discard,
  );
  let cleared = 0;
  for (const job of targets) {
    try {
      await discardLocalCopy(job.job_id);
      cleared += 1;
    } catch {
      // continue clearing remaining failed records
    }
  }
  return { ok: true, cleared };
}
