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
  target_keys: string[];
  // Only byte-confirmed pairs, not a guess from similar titles or durations.
  same_cut_ids: number[];
}
export interface LocalCopyJob {
  job_id: string;
  item_id: number;
  source_id: number;
  label: string;
  title: string;
  target_name: string;
  state: 'queued' | 'copying' | 'checking' | 'indexing' | 'ready' | 'failed' | 'paused';
  status_text: string;
  message: string;
  bytes_done: number;
  bytes_total: number;
  can_retry: boolean;
  local_source_id: number | null;
}
export interface Copies {
  item_id: number;
  sources: CopySource[];
  targets: Array<{library_key: string; name: string}>;
  jobs: LocalCopyJob[];
  can_manage: boolean;
}
export const fetchLocalCopies = (itemId?: number) =>
  transport.request<Copies>('/api/v1/local-copies' + (itemId ? '?item_id=' + itemId : ''));

export const listCopyCandidates = (q: string) =>
  transport.request<{items: Array<{item_id: number; title: string; number: string}>}>(
    '/api/v1/local-copies/candidates?q=' + encodeURIComponent(q),
  );

export const requestLocalCopy = (item: number, from: CopySource, to: string) =>
  transport.request<LocalCopyJob>('/api/v1/local-copies', {
    method: 'POST',
    body: JSON.stringify({item_id: item, source_id: from.source_id, target_library_key: to, choice: from.choice}),
  });

export const retryLocalCopy = (job: string) =>
  transport.request<LocalCopyJob>('/api/v1/local-copies/' + encodeURIComponent(job) + '/retry', {
    method: 'POST',
    body: JSON.stringify({}),
  });
