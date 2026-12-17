import { transport } from '@/adapters/transport';

export type DownloadState = 'queued' | 'waiting_login' | 'waiting_destination' | 'waiting_quota' |
  'waiting_space' | 'waiting_resource' | 'sending' | 'submitted' | 'running' | 'downloaded' |
  'needs_review' | 'failed' | 'completed' | 'cancelled';

export interface DownloadTask {
  task_id: string;
  canonical_key: string;
  target_mark?: string;
  title: string;
  provider: string;
  sources: string[];
  state: DownloadState;
  priority: number;
  legacy_order: number | null;
  paused: boolean;
  migration_hold: boolean;
  destination_key: string;
  progress: number | null;
  reason: string;
  updated_at: string;
  revision: number;
  actions: DownloadAction[];
}
export type DownloadAction = 'pause' | 'resume' | 'cancel' | 'prioritize' | 'normalize' | 'check';
export type DownloadTab = 'active' | 'review' | 'completed' | 'all';
export interface DownloadProvider {
  id: string;
  name: string;
  state: string;
  authorization?: 'qr' | 'external';
  account_label?: string;
  quota_total?: number;
  quota_left?: number;
  free_bytes?: number;
  destinations: { key: string; label: string; name: string }[];
}
export type DownloadProtocol = 'magnet' | 'ed2k';
export type Routing = Partial<Record<DownloadProtocol, string>>;
export interface DownloadChoices {
  attention?: number;
  services: { id: string; name: string }[];
  routes: Routing;
  dispatch_enabled: boolean;
}
export interface DownloadList {
  routes: Routing;
  items: DownloadTask[];
  counts: Record<DownloadTab, number>;
  total: number;
  providers: DownloadProvider[];
  dispatch_enabled: boolean;
  edition_check_in?: number | null;
  edition_dispatch?: { target_mark: string; delayed: boolean }[];
  edition_routes?: { protocol: DownloadProtocol; provider: string; label: string }[];
  can_download: boolean;
}
const base = '/api/v1/downloads';
const send = <T,>(path: string, body: Record<string, unknown>) =>
  transport.request<T>(base + path, { method: 'POST', body: JSON.stringify(body) });
export function listDownloads(tab: DownloadTab, offset: number, limit = 30) {
  return transport.request<DownloadList>(base + '?tab=' + tab + '&offset=' + offset + '&limit=' + limit);
}
export const changeDownload = (task: DownloadTask, action: DownloadAction) =>
  send<DownloadTask>('/tasks/' + encodeURIComponent(task.task_id), { action, revision: task.revision });
const providerPath = (provider: string) => '/providers/' + encodeURIComponent(provider);
export interface LoginStatus {
  state: string;
  code?: string;
  login_id?: string;
  qr_data_url?: string;
  expires_in?: number;
}
export const startLogin = (provider: string) => send<LoginStatus>(providerPath(provider) + '/login', {});
export const pollLogin = (provider: string, loginId: string) =>
  send<LoginStatus>(providerPath(provider) + '/login/poll', { login_id: loginId });
export const refreshDownloadProvider = (provider: string) =>
  send<DownloadProvider>(providerPath(provider) + '/status', {});
export interface Destination { id: string; name: string }
export const listDownloadFolders = (provider: string, parent: string) =>
  send<{ items: Destination[] }>(providerPath(provider) + '/folders', { parent_id: parent || '0' });
export const setDestination = (provider: string, key: string, folder: Destination) =>
  send<DownloadProvider>(providerPath(provider) + '/destination', { key, folder_id: folder.id });

export const downloadChoices = () => transport.request<DownloadChoices>(base + '/choices');
export const chooseRoute = (protocol: DownloadProtocol, provider: string, previous: string) =>
  send<{ protocol: DownloadProtocol; provider: string }>('/routes', { protocol, provider, previous });
export const selectDownload = (itemId: number, selectedUri: string, provider: string, useRoute: boolean) =>
  send<{ created: boolean; task: DownloadTask }>('/selections', {
    item_id: itemId, selected_uri: selectedUri, provider, use_route: useRoute,
  });
