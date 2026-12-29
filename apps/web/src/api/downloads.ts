import { transport } from '@/adapters/transport';

export type DownloadState = 'queued' | 'waiting_login' | 'waiting_destination' | 'waiting_quota' |
  'waiting_space' | 'waiting_resource' | 'sending' | 'submitted' | 'running' | 'downloaded' |
  'needs_review' | 'failed' | 'completed' | 'cancelled';

export interface TaskObservation {
  status: 'watching' | 'stalled' | 'unknown' | 'waiting';
  last_progress_at: number | null;
  last_success_at: number | null;
  checked_at: number | null;
  next_check_at: number | null;
  queue_role?: 'occupied' | 'waiting';
  capacity_known: boolean;
}
export interface RemoteCancelCapability {
  scope: 'intermediate' | 'cloud';
  confirmation: string;
}
export type RemoteCancelStatus = 'pending' | 'unknown' | 'confirmed';
export interface QueueAlert {
  key: string;
  provider: string;
  waiting: number;
  stalled: number;
  occupied: number;
  capacity: number;
  observed_at: number;
  expires_at: number;
}
type ReviewCounts = Record<'manual' | 'waiting' | 'failed', number>;

export interface DownloadTask {
  review_kind?: keyof ReviewCounts;
  has_remote_receipt?: boolean;
  intermediate_released?: boolean;
  can_compare?: boolean;
  intermediate?: boolean;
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
  intent?: DownloadIntent;
  can_choose_folder?: boolean;
  can_retarget?: boolean;
  retarget_reason?: string;
  can_recover?: boolean;
  can_pair_arrival?: boolean;
  match_state?: "indexed" | "mapping";
  match_library?: string;
  matched_item_id?: number;
  matched_source_id?: number;
  arrival_candidate?: {
    source_id: number;
    item_id: number;
    file_name: string;
    library_name: string;
  };
  can_confirm_arrival?: boolean;
  can_move_to_backup?: boolean;
  backup_label?: string;
  check_hint?: string;
  receipt_uncertain?: boolean;
  inventory_checked_at?: number;
  remote_outcome?: 'failed' | 'downloaded';
  auto_check?: boolean;
  awaiting_version_check?: boolean;
  remote_queue_state?: 'remote_queued' | 'remote_stalled' | 'running_stalled';
  observation?: TaskObservation;
  remote_cancel?: RemoteCancelCapability;
  cancel_status?: RemoteCancelStatus;
  library_owned?: boolean;
  library_any_online?: boolean;
  library_summary?: string;
}
export type DownloadAction = 'pause' | 'resume' | 'cancel' | 'dismiss' | 'prioritize' | 'normalize' | 'check' | 'confirm_arrival' | 'mark_arrived' | 'move_to_backup';
export type ReviewBatchAction = 'recheck_all' | 'confirm_arrivals' | 'dismiss_failed' | 'move_to_backup' | 'reconcile_owned';
export interface ReviewBatchResult {
  action: ReviewBatchAction;
  checked?: number;
  completed?: number;
  failed?: number;
  still_review?: number;
  confirmed?: number;
  dismissed?: number;
  reconciled?: number;
  moved?: number;
  skipped?: number;
  arrival_candidates?: number;
}
export type DownloadTab = 'active' | 'review' | 'completed' | 'all';
export interface AccountSetup {
  revision: string;
  drivers: string[];
  instructions: string;
}
export interface InstallableReceiver {
  id: string;
  name: string;
  description: string;
}
export interface AccountConnectPayload {
  endpoint: string;
  username: string;
  password: string;
  otp: string;
  driver: string;
  revision: string;
  confirm: true;
}
export interface AccountConnectResult {
  connected: boolean;
  provider?: DownloadProvider;
  reason?: string;
}
export interface DownloadProvider {
  id: string;
  name: string;
  state: string;
  authorization?: 'qr' | 'external' | 'account';
  connection_checked?: boolean;
  account_label?: string;
  quota_total?: number;
  quota_left?: number;
  free_bytes?: number;
  destinations: { key: string; label: string; name: string; description?: string; custom?: boolean; waiting_count?: number; waiting_revision?: string }[];
  place_rules?: boolean;
  inbox_mapping?: boolean;
  account_setup?: AccountSetup;
}
export type DownloadProtocol = 'magnet' | 'ed2k';
export type Routing = Partial<Record<DownloadProtocol, string>>;
export interface SelectionPolicy {
  revision: string;
  routes: Partial<Record<DownloadProtocol, { provider: string; name: string; key: string; label: string; folder?: string; available: boolean }>>;
}
export interface DownloadChoices {
  link_shelf?: boolean;
  intent_preview?: boolean;
  restricted?: boolean;
  selection?: SelectionPolicy | null;
  attention?: number;
  review_counts?: ReviewCounts;
  services: { id: string; name: string }[];
  routes: Routing;
  dispatch_enabled: boolean;
}
export type EditionRoute = {
  protocol: DownloadProtocol; provider: string; label: string; target_mark: string;
  name: string; folder: string; state: string; fallback: string; exact: boolean;
};
export type BatchChoiceDuration = 'next' | 'always';
export interface BatchChoiceOption {
  provider: string;
  name: string;
  folder: string;
  state: string;
  available: boolean;
  reason: string;
}
export interface BatchChoice {
  id: string;
  label: string;
  target_mark: string;
  revision: string;
  default_text: string;
  selected: string;
  duration: BatchChoiceDuration;
  blocked: boolean;
  options: BatchChoiceOption[];
  last?: { name: string; count: number };
}
export interface RotationLane {
  unsupported?: boolean;
  name: string; provider: string; enabled: boolean; available: boolean;
  backup: boolean; halted: boolean; revision: string; checking: boolean;
  busy?: number; waiting?: number; waiting_quota?: number; sampled?: number;
}
export interface Schedule { groups: Record<string, number>; lanes: RotationLane[] }
export interface DownloadList {
  review_counts?: ReviewCounts;
  schedule?: Schedule;
  server_time?: number;
  completed_view?: boolean;
  link_shelf?: boolean;
  saved_count?: number;
  intent_preview?: boolean;
  restricted?: boolean;
  selection?: SelectionPolicy | null;
  routes: Routing;
  items: DownloadTask[];
  counts: Record<DownloadTab, number>;
  total: number;
  providers: DownloadProvider[];
  installable?: InstallableReceiver[];
  dispatch_enabled: boolean;
  edition_check_in?: number | null;
  edition_dispatch?: { target_mark: string; delayed: boolean }[];
  edition_routes?: EditionRoute[];
  batch_choices?: BatchChoice[];
  retarget?: boolean;
  queue_alerts?: QueueAlert[];
  arrival_candidates?: number;
  backup_candidates?: number;
  clearable_review_count?: number;
  already_in_library_review_count?: number;
  can_download: boolean;
}
const base = '/api/v1/downloads';
const send = <T,>(path: string, body: Record<string, unknown>) =>
  transport.request<T>(base + path, { method: 'POST', body: JSON.stringify(body) });
export function listDownloads(tab: DownloadTab, offset: number, limit = 30, queue?: string) {
  const queueParam = queue ? '&queue=' + encodeURIComponent(queue) : '';
  return transport.request<DownloadList>(base + '?tab=' + tab + '&offset=' + offset + '&limit=' + limit + queueParam);
}
export interface Alternatives {
  items: { name: string; choice: string }[]; service?: string; folder?: string; confirmed: boolean;
}
export const compareLinks = (task: DownloadTask, choice = '') =>
  send<Alternatives>('/tasks/' + encodeURIComponent(task.task_id) + '/alternatives', { revision: task.revision, choice });
export const changeRotation = (lane: RotationLane, enabled: boolean, backup: boolean) =>
  send<RotationLane>('/rotation', { provider: lane.provider, revision: lane.revision, enabled, backup });
export const changeDownload = (task: DownloadTask, action: DownloadAction) =>
  send<DownloadTask>('/tasks/' + encodeURIComponent(task.task_id), { action, revision: task.revision });
export const reviewBatchDownloads = (action: ReviewBatchAction) =>
  send<ReviewBatchResult>('/review-batch', { action });
export const currentInventoryMatch = (taskId: string) =>
  transport.request<{ item_id?: number; source_id?: number }>(
    base + '/tasks/' + encodeURIComponent(taskId) + '/inventory-match',
  );
export const remoteCancelDownload = (task: DownloadTask, confirmation: string) =>
  send<DownloadTask>('/tasks/' + encodeURIComponent(task.task_id) + '/remote-cancel', {
    revision: task.revision,
    confirm: true,
    confirmation,
  });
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
export const enableDownloadReceiver = (id: string) =>
  send<Record<string, unknown>>('/receivers/' + encodeURIComponent(id) + '/enable', {});
export function connectDownloadProvider(
  provider: string,
  payload: AccountConnectPayload,
  signal?: AbortSignal,
): Promise<AccountConnectResult> {
  if (signal?.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'));
  return transport.request<AccountConnectResult>(
    base + providerPath(provider) + '/connect',
    { method: 'POST', body: JSON.stringify(payload), redirect: 'error', signal, timeoutMs: 38000 },
  );
}
export interface Destination { id: string; name: string }
export const listDownloadFolders = (provider: string, parent: string) =>
  send<{ items: Destination[] }>(providerPath(provider) + '/folders', { parent_id: parent || '0' });
export const setDestination = (provider: string, key: string, folder: Destination, waitingRevision?: string) =>
  send<DownloadProvider>(providerPath(provider) + '/destination', { key, folder_id: folder.id,
    ...(waitingRevision ? { waiting_revision: waitingRevision } : {}) });
export const chooseTaskFolder = (task: DownloadTask, folder: Destination) =>
  send<DownloadTask>('/tasks/' + encodeURIComponent(task.task_id) + '/folder', {
    revision: task.revision, folder_id: folder.id, confirm: true,
  });
export interface ArrivalLibraryOption {
  id: number;
  name: string;
  suggested: boolean;
}
export interface ArrivalLibraryPlan {
  revision: string;
  folder: string;
  libraries: ArrivalLibraryOption[];
  count: number;
}
export const readTaskArrival = (taskId: string) =>
  transport.request<ArrivalLibraryPlan>(base + '/tasks/' + encodeURIComponent(taskId) + '/arrival');
export const pairTaskArrival = (taskId: string, revision: string, libraryId: number) =>
  send<{ ok: boolean }>('/tasks/' + encodeURIComponent(taskId) + '/arrival', {
    revision,
    library_id: libraryId,
    confirm: true,
  });
export const chooseBatchDestination = (
  id: string,
  revision: string,
  provider: string,
  duration: BatchChoiceDuration,
) =>
  send<BatchChoice>('/batch-choice', {
    id,
    revision,
    provider,
    duration,
    confirm: true,
  });

export interface RetargetPreviewItem {
  task_id: string;
  revision: number;
  title: string;
  canonical_key: string;
  provider: string;
  service: string;
  folder: string;
  protocol: string;
  state: string;
  paused: boolean;
  eligible: boolean;
  reason: string;
  proof: string;
}
export interface RetargetPreview {
  service: string;
  folder: string;
  state: string;
  quota_left?: number | null;
  quota_total?: number | null;
  items: RetargetPreviewItem[];
  eligible: number;
  recovery?: boolean;
}
export interface RetargetConfirmItem {
  task_id: string;
  changed: boolean;
  reason: string;
}
export interface RetargetConfirmResult {
  changed: number;
  items: RetargetConfirmItem[];
}
export const previewRetargetTasks = (
  provider: string,
  folderId: string,
  items: { task_id: string; revision: number }[],
  options?: { recover?: boolean },
) =>
  send<RetargetPreview>('/retarget/preview', {
    provider,
    folder_id: folderId,
    items,
    ...(options?.recover ? { recover: true } : {}),
  });
export const confirmRetargetTasks = (
  provider: string,
  folderId: string,
  items: { task_id: string; revision: number; proof: string }[],
  options?: { recover?: boolean; failureConfirmed?: boolean },
) =>
  send<RetargetConfirmResult>('/retarget/confirm', {
    provider,
    folder_id: folderId,
    confirm: true,
    items,
    ...(options?.recover && options?.failureConfirmed
      ? { recover: true, failure_confirmed: true }
      : {}),
  });

export const downloadChoices = () => transport.request<DownloadChoices>(base + '/choices');
export const chooseRoute = (protocol: DownloadProtocol, provider: string, previous: string) =>
  send<{ protocol: DownloadProtocol; provider: string }>('/routes', { protocol, provider, previous });
export const selectDownload = (itemId: number, selectedUri: string, provider: string, useRoute: boolean, selectionRevision?: string, planRevision?: string, folderKey?: string, onceFolderId?: string) =>
  send<{ created: boolean; task: DownloadTask; work_revision?: string }>('/selections', {
    item_id: itemId, selected_uri: selectedUri, provider, use_route: useRoute,
    ...(selectionRevision ? { selection_revision: selectionRevision } : {}),
    ...(planRevision ? { plan_revision: planRevision, ...(onceFolderId ? { once_folder_id: onceFolderId } : { folder_key: folderKey || '' }) } : {}),
  });

export type TransferAction = Exclude<DownloadAction, 'cancel' | 'dismiss'> | 'retry';
export interface TransferRow {
  id: string;
  kind: 'cloud' | 'local';
  title: string;
  status: string;
  detail: string;
  progress: number | null;
  bytes_done: number;
  bytes_total: number;
  rate_bps: number | null;
  eta_seconds?: number | null;
  rate_kind?: 'estimate' | 'measured' | 'waiting' | 'unchanged' | 'stale';
  phase?: string;
  actions: TransferAction[];
  revision: number;
  needs_setup: boolean;
  bucket: 'active' | 'attention' | 'done';
  problem: boolean;
}
export interface TransferSnapshot {
  requires_action?: number;
  failed_count?: number;
  user_id: number;
  active: number;
  attention: number;
  can_local: boolean;
  setup: boolean;
  items: TransferRow[];
}
export const transferActivity = (details: boolean) =>
  transport.request<TransferSnapshot>(base + '/activity' + (details ? '?details=true' : ''), { timeoutMs: 10000 });

export async function controlTransfer(row: TransferRow, action: TransferAction) {
  if (!row.actions.includes(action)) throw new Error('请刷新原任务。');
  if (row.kind === 'cloud' && action !== 'retry') {
    const result = await send<DownloadTask>('/tasks/' + encodeURIComponent(row.id), { action, revision: row.revision });
    if (action === 'check') {
      if (result.state === 'completed') {
        if (!result.receipt_uncertain) return '已确认入库';
        if (result.remote_outcome === 'failed') return '目标版本已入库 · 网盘回报失败';
        if (result.remote_outcome === 'downloaded') return '目标版本已入库，网盘也已确认下载完成';
        return '目标版本已入库 · 网盘回执未确认';
      }
      if (result.awaiting_version_check) return '暂时无法确认版本，等来源刷新后再次核对。未重新发送。';
      if (result.state === 'needs_review') {
        return result.auto_check === true
          ? '暂未确认入库，新文件入库后会自动核对，未重新发送。'
          : '暂未确认入库，未重新发送。';
      }
      return '已核对原任务，未重新发送。';
    }
    return result.paused ? '已暂停排队' : '已更新排队状态';
  }
  if (row.kind === 'local' && ['pause', 'resume', 'retry'].includes(action)) {
    const op = action === 'pause' ? 'pause' : 'retry';
    const path = '/api/v1/local-copies/' + encodeURIComponent(row.id) + '/' + op + '?generation=' + row.revision;
    const result = await transport.request<{ state: string; pausing?: boolean }>(path, { method: 'POST', body: '{}' });
    if (result.pausing) return '正在暂停，等待当前一小段写完';
    if (result.state === 'paused') return '本地保存已暂停';
    if (result.state === 'ready') return '本地副本已就绪';
    if (op === 'pause') return '已进入核验阶段，不能再暂停';
    return '已继续原任务';
  }
  throw new Error('该操作暂不可用。');
}

// No identifiers or titles cross components. Every listener reloads its current account.
export const TRANSFERS_CHANGED = 'avera:transfers-changed';
export const transfersChanged = () => window.dispatchEvent(new Event(TRANSFERS_CHANGED));

export interface DownloadIntent {
  source: string; decision: string; purpose: string; marks: string[]; library: string;
  folder: string; destination_label: string; rule: string; service: string;
  protocol?: DownloadProtocol; explanation?: string; fallback?: string;
}
export interface StoredLink {
  id: string; title: string; number: string; source: string; protocol: DownloadProtocol;
  marks: string[]; created_at: string; submitted: boolean;
}
export interface SaveLink {
  download_ticket?: string;
  selected_uri: string; item_id?: number; catalog_id?: number; canonical_key?: string;
  title?: string; origin?: 'manual' | 'discovery' | 'sniff' | 'creator' | 'drama';
}
export interface SelectionDraft {
  item_id?: number; selected_uri?: string; link_id?: string;
  provider: string; use_route?: boolean; selection_revision?: string; folder_key?: string; once_folder_id?: string;
}
export interface SelectionPreview extends DownloadIntent {
  resource_only?: boolean;
  category_mismatch?: boolean;
  revision: string; can_confirm: boolean; note: string; title: string; number: string;
  provider: string; folder_key: string; existing: boolean;
  can_choose_folder?: boolean; service_state?: string; auto_submit?: boolean;
  history_review?: { stage: 'queued' | 'verify'; observed_at: string };
  destinations: { key: string; name: string; label: string }[];
}
export const saveLink = (item: SaveLink) =>
  send<{ created: boolean; id: string }>('/links/save', { ...item });
export const listStoredLinks = (q = '', offset = 0, limit = 30) =>
  send<{ items: StoredLink[]; total: number; user_id: number }>('/links/list', { q, offset, limit });
export const copyStoredLinks = (ids: string[]) => send<{ uris: string[] }>('/links/copy', { ids });
export const removeStoredLinks = (ids: string[]) => send<{ removed: number }>('/links/remove', { ids });
export const previewDownloads = (picks: SelectionDraft[]) =>
  send<{ items: SelectionPreview[]; groups: {service: string; folder: string; count: number}[] }>('/preview', { picks });
export const confirmSelection = (draft: SelectionDraft, revision: string, confirmHistory = false) =>
  send<{ created: boolean; task: DownloadTask }>('/selections', { ...draft, plan_revision: revision, ...(confirmHistory ? { confirm_history: true } : {}) });

export interface FolderRule {
  key: string; source?: string; decision?: string; purpose?: string; marks: string[];
}
export interface FolderPreferences {
  revision: string; connected: boolean; needs_review: boolean;
  options: {
    source: Record<string,string>; decision: Record<string,string>; purpose: Record<string,string>;
    marks: string[];
  };
  rules: FolderRule[];
  destinations: { key: string; name: string; label: string; custom?: boolean; description?: string }[];
}
export type FolderChange = {revision: string} & (
  { action: 'rules'; rules: FolderRule[] } |
  { action: 'add'; folder_id: string; label: string } |
  { action: 'remove'; key: string }
);
export const readPlaces = (provider: string) =>
  transport.request<FolderPreferences>(base + providerPath(provider) + '/places');
export const updatePlaces = (provider: string, info: FolderChange) =>
  send<FolderPreferences>(providerPath(provider) + '/places', { ...info });

export interface InboxSettings {
  revision: string;
  destinations: { key: string; label: string; name: string; library_id: number | null; stale: boolean }[];
  libraries: { id: number; name: string; used: boolean }[];
}
export const readInboxes = (provider: string) =>
  transport.request<InboxSettings>(base + providerPath(provider) + '/inboxes');
export const setInbox = (provider: string, info: { revision: string; key: string; library_id: number | null }) =>
  send<InboxSettings>(providerPath(provider) + '/inboxes', { ...info });

export interface CompletedWork {
  number: string;
  title: string;
  display_title?: string;
  item_id?: number;
  updated_at: string;
  cloud: (Pick<DownloadTask,'task_id'|'provider'|'intent'|'matched_item_id'|'matched_source_id'|'match_library'|'inventory_checked_at'|'remote_outcome'> & {
    state: 'downloaded' | 'completed'; already_present: boolean; receipt_uncertain?: boolean; reason?: string;
  })[];
  local: { item_id: number; local_source_id: number; target_name: string }[];
}
export const completedWorks = (
  offset: number,
  limit: number,
  opts?: { q?: string; scope?: 'all' | 'cloud' | 'local' },
) => {
  const sp = new URLSearchParams({ offset: String(offset), limit: String(limit) });
  if (opts?.q?.trim()) sp.set('q', opts.q.trim());
  if (opts?.scope && opts.scope !== 'all') sp.set('scope', opts.scope);
  return transport.request<{ items: CompletedWork[]; total: number }>(`${base}/completed?${sp.toString()}`);
};
