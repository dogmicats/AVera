import { transport } from '@/adapters/transport';
import type { MediaItem } from '@/types/amane';
import type {
  AdminUserRecord,
  AuthSecuritySettings,
  CloudUserPreferences,
  PublicLoginUser,
} from '@/types/amane';

/* =========================================================================
 * AVera Official `/api/v1/*` Complete Typed Client
 * Strictly adheres to Cookie + X-AVera-CSRF (Web) / Keyring Bearer (Desktop)
 * ========================================================================= */

export interface CreatorV1 {
  review_reason?: string;
  measured_seconds?: number;
  measured_count?: number;
  latest_source_at?: string;
  id: number;
  name: string;
  creator_kind?: string;
  avatar_url?: string;
  preview_images?: string[];
  preview_posters?: string[];
  platform?: string;
  display_platform?: string;
  bio?: string;
  display_bio?: string;
  tags?: string[];
  style_tags?: string[];
  signature_works?: string[];
  profile_label?: string;
  aliases?: string[];
  social_handle?: string;
  item_count: number;
  open_duplicates: number;
}

interface CreatorSuggestion {
  name: string;
  count: number;
  item_ids: number[];
  creator_kind: string;
}

export interface DedupSide {
  source_id?: number;
  item_id?: number;
  canonical_key?: string;
  title?: string;
  file_name?: string;
  file_path?: string;
  file_size?: number;
  duration_sec?: number;
  width?: number;
  height?: number;
  fps?: number;
  bitrate_kbps?: number;
  codec?: string;
  watermark_penalty?: number;
  quality_label?: string;
  preview_frames?: string[];
  preview_timestamps?: number[];
  missing?: boolean;
}

export interface SmartGroup {
  group_key: string;
  icon: string;
  name: string;
  pinned?: boolean | number;
  visibility_mode?: 'normal' | 'hide_home' | 'private' | string;
  item_count: number;
  preview_posters: string[];
  include_keys?: string[];
  filter: { year_from?: string; year_to?: string; [k: string]: unknown };
}

type Page<T> = { items: T[]; total: number };
export interface DedupCandidate {
  id: number;
  confidence: number;
  match_kind?: string;
  match_label?: string;
  offset_sec?: number;
  recommended_keep?: 'a' | 'b' | string;
  duration_diff_sec?: number | null;
  evidence_summary?: string;
  detail?: {
    frames_compared?: number;
    compilation_side?: string;
    quality_a?: number;
    quality_b?: number;
  };
  side_a: DedupSide;
  side_b: DedupSide;
}

function postV1<T = { ok: boolean }>(path: string, payload: object) {
  return transport.request<T>(`/api/v1/${path}`, { method: 'POST', body: JSON.stringify(payload) });
}

export interface StudioCardV1 {
  studio: string;
  item_count: number;
  preview_posters: string[];
}

export function fetchUnassignedItemsV1(contentType = 'cn_selfie', q = '', limit = 80, offset = 0) {
  const sp = new URLSearchParams({ content_type: contentType, limit: String(limit), offset: String(offset) });
  if (q.trim()) sp.set('q', q.trim());
  return transport.request<Page<MediaItem>>(`/api/v1/creators/unassigned?${sp}`);
}

export interface UnassignedFolderV1 {
  name_hint?: string;
  library_key: string;
  library_name: string;
  folder: string;
  item_count: number;
  sample_titles: string[];
  item_ids: number[];
}

export function fetchUnassignedFoldersV1(contentType = 'cn_selfie') {
  const sp = new URLSearchParams({ content_type: contentType });
  return transport.request<{ ok: boolean; folders: UnassignedFolderV1[]; total: number }>(
    `/api/v1/creators/unassigned-folders?${sp}`,
  );
}

export function claimFolderToCreatorV1(payload: {
  library_key: string;
  folder: string;
  creator_id?: number;
  creator_name?: string;
  content_type?: string;
  remember?: boolean;
}) {
  return postV1<{
    ok: boolean;
    creator_id: number;
    creator_name: string;
    library_key: string;
    folder: string;
    claimed: number;
    remembered: boolean;
  }>('creators/claim-folder', { content_type: 'cn_selfie', remember: true, ...payload });
}

export function claimItemToCreatorV1(creatorId: number, itemId: number) {
  return postV1(`creators/${creatorId}/claim-item`, { item_id: itemId });
}

export function fetchCategoryStudiosV1(contentType = 'western', q = '', limit = 120, offset = 0) {
  const sp = new URLSearchParams({ content_type: contentType, limit: String(limit), offset: String(offset) });
  if (q.trim()) sp.set('q', q.trim());
  return transport.request<Page<StudioCardV1>>(`/api/v1/creators/studios?${sp}`);
}

export function fetchV1LlmModels(payload: { profile_id?: string; draft?: Record<string, unknown> }) {
  return transport.request<{ ok: boolean; models: string[]; error?: string }>('/api/v1/ai/llm/models', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 12000,
  });
}

export function purgeRecycleBinV1(recycleId?: number) {
  if (recycleId !== undefined) {
    return transport.request<{ ok: boolean; purged: number; freed_gb: number; read_only_blocked?: boolean }>(
      `/api/v1/quality/recycle-bin/${recycleId}`,
      { method: 'DELETE' },
    );
  }
  return postV1<{ ok: boolean; purged: number; freed_gb: number; read_only_blocked?: boolean }>(
    'quality/recycle-bin/purge',
    {},
  );
}

export function fetchCreatorsV1(params: {
  creator_kind?: string; q?: string; sort?: string; limit?: number; offset?: number; owned_only?: boolean;
}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query.set(key, String(value));
  }
  return transport.request<Page<CreatorV1> & {review_count?: number}>(`/api/v1/creators?${query}`);
}

export interface CnFeedItemV1 {
  id: number;
  canonical_key: string;
  title: string;
  raw_title: string;
  duration_sec: number;
  file_size: number;
  resolution: string;
  poster: string;
  has_poster: boolean;
  arrived_at: string;
  creators: Array<{ id: number; name: string }>;
  has_creator: boolean;
  tags: string[];
}

export function fetchCnFeedV1(params: {
  scope?: 'all' | 'unassigned' | 'assigned';
  length?: 'all' | 'long' | 'short';
  sort?: 'latest' | 'duration_desc' | 'random';
  q?: string;
  limit?: number;
  offset?: number;
}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query.set(key, String(value));
  }
  return transport.request<Page<CnFeedItemV1>>(`/api/v1/creators/cn-feed?${query}`);
}

export interface ReorganizeCnResponse {
  ok: boolean;
  dry_run: boolean;
  dictionary_size?: number;
  summary: {
    discover_synced: number;
    removed_garbage: number;
    rescued_creators: number;
    merged_variants: number;
    covers_generated: number;
    avatars_generated: number;
  };
}

export function reorganizeCnInfluencersV1(payload?: {
  dry_run?: boolean;
  use_llm?: boolean;
  backfill_visuals?: boolean;
  visual_limit?: number;
}) {
  return transport.request<ReorganizeCnResponse>('/api/v1/creators/reorganize-cn', {
    method: 'POST',
    body: JSON.stringify(payload ?? { dry_run: false, use_llm: true, backfill_visuals: true, visual_limit: 160 }),
  });
}

export type CreatorDetailOrder = 'default' | 'latest_source' | 'release';

export function fetchCreatorDetailV1(
  creatorId: number,
  ownedOnly = false,
  offset = 0,
  order: CreatorDetailOrder = 'default',
) {
  const params = new URLSearchParams({ offset: String(offset), limit: '120' });
  if (ownedOnly) params.set('owned_only', 'true');
  if (order !== 'default') params.set('order', order);
  return transport.request<{
    creator: CreatorV1; works: MediaItem[]; total?: number; has_more?: boolean;
  }>(`/api/v1/creators/${creatorId}?${params}`);
}

export function fetchCreatorSuggestionsV1(limit = 16) {
  return transport.request<Page<CreatorSuggestion>>(`/api/v1/creators/suggestions?limit=${limit}`);
}

export function claimCreatorSuggestionV1(name: string, suggestion?: CreatorSuggestion) {
  return postV1('creators/claim-suggestion', {
    name, creator_kind: suggestion?.creator_kind, item_ids: suggestion?.item_ids,
  });
}

export function dismissCreatorSuggestionV1(name: string) {
  return postV1('creators/dismiss-suggestion', { name, token: name });
}

export function unlinkCreatorWorkV1(creatorId: number, itemId: number) {
  return transport.request<{ ok: boolean }>(`/api/v1/creators/${creatorId}/works/${itemId}`, { method: 'DELETE' });
}

export function cropCreatorAvatarV1(creatorId: number) {
  return postV1(`creators/${creatorId}/crop-avatar`, {});
}

export function fetchDedupCandidatesV1(status = 'open', limit = 40) {
  return transport.request<Page<DedupCandidate>>(
    `/api/v1/dedup/candidates?status=${encodeURIComponent(status)}&limit=${limit}`,
  );
}

export function resolveDedupCandidateV1(candId: number, action: 'merge_keep_a' | 'merge_keep_b' | 'dismiss') {
  // The server folds versions without recycling either media file.
  return postV1(`dedup/candidates/${candId}/resolve`, action === 'dismiss'
    ? { action } : { action: 'merge_fold', keep_side: action === 'merge_keep_a' ? 'a' : 'b' });
}

export async function fetchSmartGroupsV1() {
  const res = await transport.request<Page<SmartGroup>>('/api/v1/groups?include_previews=true');
  return res.items;
}

export function createSmartGroupV1(payload: {
  name: string;
  icon?: string;
  filter: Record<string, unknown>;
  pinned?: boolean;
  visibility_mode?: 'normal' | 'hide_home' | 'private';
}) {
  return postV1<{ ok: boolean; group: SmartGroup }>('groups', payload);
}

export function previewSmartGroupV1(filter: Record<string, unknown>) {
  return postV1<{ ok: boolean; total: number; sample_posters?: string[] }>('groups/preview', { filter });
}

export function deleteSmartGroupV1(groupKey: string) {
  return transport.request<{ ok: boolean }>(`/api/v1/groups/${encodeURIComponent(groupKey)}`, {
    method: 'DELETE',
  });
}

export interface ContentTypeMetaV1 {
  key: string;
  code: string;
  label: string;
  icon?: string;
  builtin?: boolean;
  hint?: string;
  count: number;
}

export async function fetchContentTypesV1(): Promise<ContentTypeMetaV1[]> {
  const res = await transport.request<{ items?: ContentTypeMetaV1[] }>('/api/v1/catalog/content-types');
  return Array.isArray(res.items) ? res.items : [];
}

export async function applyRecommendedGroupsV1() {
  const { items: recs } = await transport.request<Page<{ group_key: string }>>('/api/v1/groups/recommendations');
  return postV1<{ created_count: number }>('groups/apply-recommendations', {
    group_keys: recs.map((r) => r.group_key),
  });
}

// --- 1. Cloud User Preferences (Theme / Card Title Fields / Grid & Still Columns / Home Modules) ---
export const DEFAULT_HOME_MODULE_KEYS = ['hero', 'continue', 'recommend', 'libraries', 'rows'] as const;
const VALID_HOME_MODULE_SET = new Set<string>(DEFAULT_HOME_MODULE_KEYS);

/**
 * 兼容服务端 `home_modules: string[]`（默认 ["hero","continue","recommend","libraries","rows"]）
 * 以及旧前端对象数组或旧默认序，始终产出合法非空的有序模块键列表。
 */
export function normalizeHomeModules(raw: unknown): string[] {
  if (!Array.isArray(raw) || raw.length === 0) {
    return [...DEFAULT_HOME_MODULE_KEYS];
  }
  const hasStockBanners = raw.some((x) => x === 'banners');
  const out: string[] = [];
  for (const entry of raw) {
    let key = '';
    if (typeof entry === 'string') {
      key = entry.trim();
    } else if (entry && typeof entry === 'object') {
      const obj = entry as { key?: unknown; enabled?: unknown };
      if (obj.enabled === false) continue;
      if (typeof obj.key === 'string') key = obj.key.trim();
    }
    if (key === 'banners') key = 'hero';
    if (VALID_HOME_MODULE_SET.has(key) && !out.includes(key)) {
      out.push(key);
    }
  }
  if (out.length === 0) {
    return [...DEFAULT_HOME_MODULE_KEYS];
  }
  // 旧内置默认序（含 banners 且 libraries 在 recommend 之前）：平滑升级为「继续观看 → 每日推荐 → 片库与分组」
  if (hasStockBanners) {
    const li = out.indexOf('libraries');
    const ri = out.indexOf('recommend');
    if (li >= 0 && ri > li) {
      out.splice(ri, 1);
      out.splice(li, 0, 'recommend');
    }
    if (!out.includes('rows')) {
      out.push('rows');
    }
  }
  return out;
}

export async function fetchUserPreferences(): Promise<CloudUserPreferences> {
  const res = await transport.request<{ ok?: boolean; preferences?: Record<string, unknown> }>('/api/v1/user/preferences');
  const p = (res.preferences || {}) as Record<string, unknown>;
  const themeVal = String(p.theme_key || p.theme || 'rose');
  const rawFields = p.card_title_fields;
  return {
    ...(p as Partial<CloudUserPreferences>),
    theme_key: themeVal,
    theme: themeVal,
    card_title_fields: Array.isArray(rawFields) && rawFields.length > 0
      ? (rawFields as CloudUserPreferences['card_title_fields'])
      : ['number', 'title', 'actors'],
    grid_columns: Number(p.grid_columns) || 4,
    still_columns: Number(p.still_columns) || 3,
    home_modules: normalizeHomeModules(p.home_modules),
  };
}

export async function updateUserPreferences(patch: Partial<CloudUserPreferences>): Promise<CloudUserPreferences> {
  const payload: Record<string, unknown> = { ...patch };
  if (patch.theme_key && !patch.theme) {
    payload.theme = patch.theme_key;
  }
  if (patch.home_modules !== undefined) {
    payload.home_modules = normalizeHomeModules(patch.home_modules);
  }
  const res = await transport.request<{ ok?: boolean; preferences?: Record<string, unknown> }>('/api/v1/user/preferences', {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
  const p = (res.preferences || payload) as Record<string, unknown>;
  const themeVal = String(p.theme_key || p.theme || patch.theme_key || 'rose');
  return {
    ...(p as Partial<CloudUserPreferences>),
    theme_key: themeVal,
    theme: themeVal,
    card_title_fields: Array.isArray(p.card_title_fields) && p.card_title_fields.length > 0
      ? (p.card_title_fields as CloudUserPreferences['card_title_fields'])
      : ['number', 'title', 'actors'],
    grid_columns: Number(p.grid_columns) || 4,
    still_columns: Number(p.still_columns) || 3,
    home_modules: normalizeHomeModules(p.home_modules),
  };
}

// --- 2. Libraries, Path Mappings, Network 4-Channel Proxies ---
export interface AveraLibrary {
  id: number;
  library_key: string;
  name: string;
  provider: 'local' | 'strm' | 'emby' | 'jellyfin' | 'legacy_amane' | string;
  root_path: string;
  read_only: number | boolean;
  mount_read_only?: boolean;
  writeback_enabled: number | boolean;
  is_cloud_mount: number | boolean;
  config?: Record<string, unknown>;
  item_count?: number;
  source_count?: number;
  last_scan_at?: string;
  monitor_status?: string;
  last_scan_status?: string;
  scan_stop_reason?: string;
  scan_scanned_count?: number;
  last_error?: string;
  fix_hint?: string;
  last_check_at?: string;
  auto_scan_interval_sec?: number;
  cloud_watch_interval_sec?: number;
  monitor_mode?: string;
  indexed_dirs?: number;
  hot_dirs?: number;
  pinned_hot_dirs?: string[];
  coverage_pct?: number;
  throttled?: boolean;
}

export interface MountEntryV1 {
  name: string;
  path: string;
  parent?: string;
  is_root?: boolean;
  is_cloud_hint?: boolean;
  suggested_content_type?: string;
  child_count?: number;
}

export interface BrowseMountsRespV1 {
  ok: boolean;
  current_path: string;
  parent_path: string;
  roots: MountEntryV1[];
  entries: MountEntryV1[];
}

export async function browseMountedDirsV1(path = ''): Promise<BrowseMountsRespV1> {
  const qs = path.trim() ? `?path=${encodeURIComponent(path.trim())}` : '';
  return transport.request<BrowseMountsRespV1>(`/api/v1/libraries/browse-mounts${qs}`);
}

export async function updateLibraryHotDirs(key: string, dirs: string[]) {
  const res = await transport.request<{ ok: boolean; error?: string; pinned_hot_dirs?: string[] }>(
    `/api/v1/libraries/${encodeURIComponent(key)}/watch-hot-dirs`,
    { method: 'PUT', body: JSON.stringify({ pinned_hot_dirs: dirs }) },
  );
  if (!res.ok) throw new Error(res.error || '未收到重点目录保存确认');
  return res;
}

export async function fetchV1Libraries(): Promise<AveraLibrary[]> {
  const res = await transport.request<{ items?: AveraLibrary[] }>('/api/v1/libraries');
  return Array.isArray(res.items) ? res.items : [];
}

export async function createV1Library(payload: {
  library_key: string;
  name: string;
  provider: string;
  root_path: string;
  read_only?: boolean;
  writeback_enabled?: boolean;
  is_cloud_mount?: boolean | null;
  initial_scan?: boolean;
  config?: Record<string, unknown>;
}): Promise<Record<string, unknown> & { initial_scan_started?: boolean }> {
  return transport.request<Record<string, unknown> & { initial_scan_started?: boolean }>('/api/v1/libraries', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function updateV1Library(
  libraryKey: string,
  payload: {
    name?: string;
    root_path?: string;
    is_cloud_mount?: boolean;
    read_only?: boolean;
    writeback_enabled?: boolean;
    auto_scan_interval_sec?: number;
    config?: Record<string, unknown>;
  },
): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/libraries/${encodeURIComponent(libraryKey)}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export async function deleteV1Library(
  libraryKey: string,
  removeOrphanItems = true,
): Promise<Record<string, unknown>> {
  return transport.request(
    `/api/v1/libraries/${encodeURIComponent(libraryKey)}?remove_orphan_items=${removeOrphanItems ? 'true' : 'false'}`,
    { method: 'DELETE' },
  );
}

export async function previewEmbyViewsV1(payload: {
  base_url: string;
  api_key: string;
  username?: string;
  library_key?: string;
}): Promise<{
  ok?: boolean;
  views?: Array<{
    id: string;
    name: string;
    collection_type?: string;
    item_count?: number;
    suggested_nsfw?: boolean;
    category_hint?: string;
  }>;
  users?: string[];
  selected_user?: string;
  selected_server_id?: string;
  selected_user_id?: string;
}> {
  return transport.request('/api/v1/libraries/emby/preview-views', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 20000,
  });
}

export async function scanV1Library(
  libraryKey: string,
  opts?: { asyncMode?: boolean },
): Promise<Record<string, unknown>> {
  const qs = opts?.asyncMode ? '?async_mode=1' : '';
  return transport.request(`/api/v1/libraries/${encodeURIComponent(libraryKey)}/scan${qs}`, {
    method: 'POST',
    body: '{}',
    timeoutMs: 120000,
  });
}

export interface PathMappingItem {
  id: number;
  name: string;
  source_prefix: string;
  target_prefix: string;
  desktop_smb_prefix: string;
  priority: number;
}

export async function fetchPathMappings(): Promise<PathMappingItem[]> {
  const res = await transport.request<{ items?: PathMappingItem[] }>('/api/v1/path-mappings');
  return Array.isArray(res.items) ? res.items : [];
}

export async function createPathMapping(payload: Omit<PathMappingItem, 'id'>): Promise<void> {
  await transport.request('/api/v1/path-mappings', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function deletePathMapping(id: number): Promise<void> {
  await transport.request(`/api/v1/path-mappings/${id}`, { method: 'DELETE' });
}

export interface ProxyChannelsResp {
  channels: {
    local_bypass_hosts?: string[];
    scraper_proxy?: string;
    site_proxies?: Record<string, string>;
    ai_proxy?: string;
  };
}

export async function fetchProxies(): Promise<ProxyChannelsResp['channels']> {
  const res = await transport.request<ProxyChannelsResp>('/api/v1/network/proxies');
  return res.channels || {};
}

export async function saveProxies(payload: ProxyChannelsResp['channels']): Promise<ProxyChannelsResp['channels']> {
  const res = await transport.request<ProxyChannelsResp>('/api/v1/network/proxies', {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
  return res.channels || {};
}

export async function testProxyChannel(channel: string, targetUrl: string): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/network/proxies/test', {
    method: 'POST',
    body: JSON.stringify({ channel, target_url: targetUrl }),
  });
}

// --- 3. Multi-Platform Migration Wizard (Amane / Emby / Jvedio) + Media Slimmer ---
export interface MigrationStage {
  key: string;
  label: string;
  status: 'pending' | 'running' | 'done' | 'skipped' | 'cancelled' | 'error' | string;
  detail?: string;
}

export interface MigrationProgressState {
  running: boolean;
  mode?: string;
  phase?: string;
  phase_label?: string;
  percent?: number;
  current?: number;
  total?: number;
  status?: string;
  cancel_requested?: boolean;
  can_resume?: boolean;
  completed_stages?: string[];
  stages?: MigrationStage[];
  result?: MigrationResult | null;
  error?: string;
  updated_at?: string;
}

export interface MigrationAutoDetect {
  ready: boolean;
  legacy_dir: string;
  legacy_user_dir: string;
  legacy_resources_dir: string;
  has_amane_db?: boolean;
  has_user_db?: boolean;
  has_resources?: boolean;
  variant?: string;
}

export interface MigrationResult {
  ok: boolean;
  accepted?: boolean;
  already_running?: boolean;
  dry_run?: boolean;
  summary?: Record<string, number>;
  tables?: Record<string, number>;
  reconciliation?: Record<string, { legacy?: number; migrated?: number; ghosts?: number }>;
  catalog_items?: number;
  sources?: number;
  warnings?: string[];
  progress?: MigrationProgressState;
  [k: string]: unknown;
}

export interface MigrationPayloadInput {
  legacy_dir: string;
  legacy_user_dir?: string;
  legacy_resources_dir?: string;
  translations_db_path?: string;
  link_mode?: string;
  include_resources?: boolean;
  resources_mode?: string;
  async_mode?: boolean;
}

export async function fetchMigrationAutoDetect(): Promise<MigrationAutoDetect> {
  return transport.request('/api/v1/migration/auto-detect');
}

export async function fetchMigrationProgress(): Promise<MigrationProgressState> {
  const res = await transport.request<{ ok?: boolean; progress?: MigrationProgressState }>('/api/v1/migration/progress');
  return res.progress || { running: false };
}

export async function cancelMigrationJob(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/migration/cancel', { method: 'POST' });
}

export async function resumeMigrationJob(payload?: Partial<MigrationPayloadInput>): Promise<MigrationResult> {
  return transport.request('/api/v1/migration/resume', {
    method: 'POST',
    body: JSON.stringify(payload || {}),
  });
}

export async function repairMigrationPosters(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/migration/repair-posters', {
    method: 'POST',
    body: JSON.stringify({}),
    timeoutMs: 120000,
  });
}

export async function runMigrationDryRun(payload: MigrationPayloadInput): Promise<MigrationResult> {
  return transport.request('/api/v1/migration/dry-run', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 60000,
  });
}

export async function runMigrationExecute(payload: MigrationPayloadInput): Promise<MigrationResult> {
  return transport.request('/api/v1/migration/run', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 180000,
  });
}

export async function runMigrationIncremental(payload: MigrationPayloadInput): Promise<MigrationResult> {
  return transport.request('/api/v1/migration/incremental', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 120000,
  });
}

export async function uploadJvedioDb(file: File, dryRun = true): Promise<Record<string, unknown>> {
  const fd = new FormData();
  fd.append('file', file);
  return transport.request(`/api/v1/migration/jvedio/upload?dry_run=${dryRun ? 'true' : 'false'}`, {
    method: 'POST',
    body: fd,
    timeoutMs: 120000,
  });
}

export interface MediaSlimProgress {
  running: boolean;
  status?: string;
  phase?: string;
  phase_label?: string;
  percent?: number;
  scanned?: number;
  total?: number;
  converted?: number;
  removed_orphans?: number;
  saved_bytes?: number;
  saved_gb?: number;
  error?: string;
}

export async function startMediaSlim(): Promise<{ ok?: boolean; progress?: MediaSlimProgress }> {
  return transport.request('/api/v1/storage/slim/start', { method: 'POST' });
}

export async function fetchMediaSlimProgress(): Promise<MediaSlimProgress> {
  const res = await transport.request<{ ok?: boolean; progress?: MediaSlimProgress }>('/api/v1/storage/slim/progress');
  return res.progress || { running: false };
}

export async function cancelMediaSlim(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/storage/slim/cancel', { method: 'POST' });
}

export async function fetchStorageReport(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/storage');
}

export async function fetchScraperMirrors(): Promise<{ ok?: boolean; pools?: Record<string, string[]>; active?: Record<string, string> }> {
  return transport.request('/api/v1/scraper/mirrors');
}

export async function updateScraperMirrors(payload: {
  pools?: Record<string, string[]>;
  active?: Record<string, string>;
}): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/scraper/mirrors', {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export async function speedTestScraperMirrors(source = 'all', autoSwitch = true): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/scraper/mirrors/speed-test', {
    method: 'POST',
    body: JSON.stringify({ source, auto_switch: autoSwitch }),
    timeoutMs: 60000,
  });
}

export async function enableNewScraperSources(): Promise<{enabled: string[]}> {
  return transport.request('/api/v1/scraper/sources/enable-new', { method: 'POST' });
}

export async function updateScraperSourceConfig(
  sourceId: string,
  patch: { enabled?: boolean; domains?: string[]; channel?: string },
): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/scraper/sources/${encodeURIComponent(sourceId)}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
}

export async function updateScraperFieldPriority(
  fieldPriority: Record<string, string[]>,
): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/scraper/field-priority', {
    method: 'PUT',
    body: JSON.stringify({ field_priority: fieldPriority }),
  });
}

export async function rollbackScraperRules(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/scraper/rules/rollback', { method: 'POST' });
}

export async function notifyLibrarySubpath(libraryKey: string, subpath = ''): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/libraries/${encodeURIComponent(libraryKey)}/notify`, {
    method: 'POST',
    body: JSON.stringify({ subpath: subpath.trim() }),
    timeoutMs: 120000,
  });
}

export interface TaskLogStep {
  step: string;
  status: 'ok' | 'warn' | 'error' | 'info';
  detail: string;
}

export interface TaskLogEntry {
  uid: string;
  id: number;
  source_table: string;
  category: string;
  action: string;
  target: string;
  status: 'ok' | 'warn' | 'error';
  summary: string;
  steps: TaskLogStep[];
  item_id: number;
  duration_ms: number;
  created_at: string;
}

export function fetchTaskLogsV1(params: { category?: string; status?: string; q?: string; limit?: number } = {}) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== undefined) query.set(name, String(value));
  }
  return transport.request<{
    ok: boolean; items: TaskLogEntry[]; total: number; counts: { all: number; ok: number; error: number };
  }>(`/api/v1/tasks/logs?${query}`);
}

export function clearTaskLogsV1() {
  return transport.request<{ ok: boolean; cleared: number }>('/api/v1/tasks/logs', { method: 'DELETE' });
}

export function reconcileTriageGhostsV1() {
  return transport.request<{
    ok: boolean; repaired_files: number; removed_orphans: number;
    pairs: Array<{ file_path: string; from: string[]; to: string; item_id: number }>;
  }>('/api/v1/triage/reconcile', { method: 'POST' });
}

export interface TriageClusterItem {
  cluster_type: 'prefix' | 'folder' | string;
  cluster_key: string;
  count: number;
  triage_ids: number[];
  samples?: string[];
  suggested_action?: string;
  suggested_content_type?: string;
}

export async function fetchTriageClusters(): Promise<{ clusters: TriageClusterItem[]; total_open?: number }> {
  const res = await transport.request<{ clusters?: TriageClusterItem[]; items?: TriageClusterItem[]; total_open?: number }>('/api/v1/triage/clusters');
  return {
    clusters: Array.isArray(res.clusters) ? res.clusters : Array.isArray(res.items) ? res.items : [],
    total_open: res.total_open,
  };
}

export type TriageBatchAction = 'ignore' | 'non_standard' | 'retry' | 'purge_sidecars';

interface TriageResult {
  ok: boolean;
  error?: string;
  reason_human?: string;
}

export async function batchTriageAction(
  ids: number[],
  action: TriageBatchAction,
): Promise<TriageResult & {
  processed: number;
  succeeded?: number;
  failed?: number;
  errors?: string[];
}> {
  return transport.request('/api/v1/triage/batch', {
    method: 'POST',
    body: JSON.stringify({ ids, action }),
    timeoutMs: 60000,
  });
}

export async function resolveTriageCluster(payload: {
  cluster_type: 'prefix' | 'folder';
  cluster_key: string;
  action: 'reclassify' | 'learn_prefix_and_rescrape' | 'ignore';
  content_type?: string;
  set_dir_default?: boolean;
  triage_ids?: number[];
}): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/triage/cluster-resolve', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 60000,
  });
}

// --- 4. Caretaker Autonomous Steward (Digest + Jobs + SLA Watchdog + Incidents + Actor Merge) ---
export type SourceSyncHealthStatus =
  | 'ok'
  | 'verification_required'
  | 'expiring'
  | 'stale'
  | 'offline'
  | 'rate_limited'
  | 'partial'
  | 'restoring'
  | 'blocked'
  | 'cache_only';

export interface SourceSyncHealth {
  status: SourceSyncHealthStatus;
  message?: string | null;
  next_step?: string | null;
  source_ok_at?: string | null;
  observed_at?: string | null;
  imported_at?: string | null;
  next_at?: string | null;
  retry_at?: string | null;
  new_count?: number | null;
  repaired_count?: number | null;
  unchanged_count?: number | null;
  held_link_count?: number | null;
  folded_count?: number | null;
  unresolved?: number | null;
  visible_count?: number | null;
  has_snapshot?: boolean | null;
}

export interface CaretakerJob {
  category?: string;
  state?: string;
  schedule_label?: string;
  can_run?: boolean;
  run_label?: string;
  job_id: string;
  name: string;
  description?: string;
  enabled: boolean | number;
  schedule_mode: string;
  sla_minutes: number;
  status: string;
  last_run_at?: string;
  last_summary?: string;
  last_error?: string;
  fix_hint?: string;
  health?: SourceSyncHealth;
}

export interface CaretakerIncident {
  reason_human?: string;
  impact_scope?: string;
  can_run?: boolean;
  id: number;
  job_id: string;
  severity: string;
  title: string;
  reason?: string;
  impact?: string;
  fix_hint?: string;
  status: string;
  created_at: string;
}

export interface CaretakerDigest {
  ok: boolean;
  headline: string;
  summary?: Record<string, unknown>;
  jobs: CaretakerJob[];
  open_incidents: CaretakerIncident[];
  recent_runs?: Array<Record<string, unknown>>;
}

export async function fetchCaretakerDigest(): Promise<CaretakerDigest> {
  return transport.request<CaretakerDigest>('/api/v1/caretaker/digest');
}

export async function runCaretakerJob(jobId: string): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/caretaker/jobs/${encodeURIComponent(jobId)}/run`, {
    method: 'POST',
    body: '{}',
    timeoutMs: 120000,
  });
}

export async function updateCaretakerJob(
  jobId: string,
  payload: { enabled?: boolean; schedule_mode?: string; sla_minutes?: number },
): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/caretaker/jobs/${encodeURIComponent(jobId)}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export async function fetchIncidentDiagnostics(incidentId: number): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/caretaker/incidents/${incidentId}/diagnostics`);
}

export async function mergeCaretakerActors(sourceName: string, targetName: string): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/caretaker/actors/merge', {
    method: 'POST',
    body: JSON.stringify({ source_name: sourceName, target_name: targetName }),
  });
}

// --- 5. Scraper 3-Tier Engine, Rule Packs, Affixes, Triage Inbox ---
export interface TriageInboxItem {
  id: number;
  file_path: string;
  library_key?: string;
  file_name?: string;
  folder_name?: string;
  guessed_number?: string;
  extracted_number?: string;
  auto_suggested?: boolean;
  reason?: string;
  reason_code?: string;
  reason_human?: string;
  impact?: string;
  fix_hint?: string;
  status: string;
  created_at?: string;
}

export async function fetchScraperSourcesHealth(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/scraper/sources/health');
}

export async function resetScraperSource(sourceId: string): Promise<void> {
  await transport.request(`/api/v1/scraper/sources/${encodeURIComponent(sourceId)}/reset`, {
    method: 'POST',
    body: '{}',
  });
}

export async function runManualScrape(payload: {
  number: string;
  file_path?: string;
  library_key?: string;
  use_cache?: boolean;
  persist?: boolean;
}): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/scraper/run', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 60000,
  });
}

export interface QuickAddCatalogItem {
  item_id: number;
  canonical_key: string;
  number: string;
  title?: string;
  poster?: string;
  status: 'created' | 'existing' | string;
  scraped?: boolean;
  scrape_note?: string;
  wanted?: boolean;
  sources_hit?: string[];
}

export interface QuickAddCatalogResponse {
  ok: boolean;
  created: number;
  existing: number;
  items: QuickAddCatalogItem[];
}

export async function quickAddNumbersV1(payload: {
  number?: string;
  numbers?: string[];
  scrape_now?: boolean;
  add_wanted?: boolean;
}): Promise<QuickAddCatalogResponse> {
  return transport.request('/api/v1/catalog/quick-add', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 90000,
  });
}

export async function rescrapeItemV1(
  itemId: number,
  payload: { number?: string; learn_affix?: boolean; use_cache?: boolean },
): Promise<TriageResult & {
  item_id: number;
  canonical_key: string;
  merged?: boolean;
  sources_hit?: string[];
  title?: string;
}> {
  return transport.request(`/api/v1/items/${itemId}/rescrape`, {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 60000,
  });
}

export async function recomputeItemMetadata(canonicalKey: string): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/scraper/recompute/${encodeURIComponent(canonicalKey)}`, {
    method: 'POST',
    body: '{}',
    timeoutMs: 30000,
  });
}

export interface RemoveItemSourceResult {
  ok: boolean;
  mode: 'record_only' | 'recycle_file';
  removed: boolean;
  source_id: number;
  item_id: number;
  canonical_key?: string;
  original_path?: string;
  recycled_path?: string;
  recycle_id?: number;
  remaining_sources?: number;
  file_untouched?: boolean;
  read_only_blocked?: boolean;
  mount_unavailable?: boolean;
  error_code?: string;
  reason_human?: string;
  action_hint?: string;
}

export async function removeItemSourceV1(
  itemId: number,
  sourceId: number,
  payload: { mode: 'record_only' | 'recycle_file'; confirmed: boolean },
): Promise<RemoveItemSourceResult> {
  return transport.request<RemoveItemSourceResult>(
    `/api/v1/items/${itemId}/sources/${sourceId}/remove`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
      timeoutMs: 30000,
    },
  );
}

export async function fetchTriageInbox(status = 'open'): Promise<{ items: TriageInboxItem[]; total: number }> {
  return transport.request(`/api/v1/triage/inbox?status=${encodeURIComponent(status)}`);
}

export async function fixTriageItem(
  triageId: number,
  manualNumber: string,
  learnAffix = true,
): Promise<TriageResult & { scrape_result?: TriageResult }> {
  return transport.request(`/api/v1/triage/${triageId}/fix`, {
    method: 'POST',
    body: JSON.stringify({ manual_number: manualNumber, learn_affix: learnAffix }),
    timeoutMs: 60000,
  });
}

export async function markTriageNonStandard(triageId: number, title: string): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/triage/${triageId}/non-standard`, {
    method: 'POST',
    body: JSON.stringify({ title }),
  });
}

export async function fetchTriageDiagnostics(triageId: number): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/triage/${triageId}/diagnostics`);
}

export interface AffixRuleEntry {
  id: number;
  pattern: string;
  kind: 'prefix' | 'suffix' | 'contains' | string;
  source?: 'builtin' | 'auto' | 'manual' | string;
  sample_filename?: string;
  hit_count?: number;
}

export async function fetchAffixRules(): Promise<AffixRuleEntry[]> {
  const res = await transport.request<{ items?: AffixRuleEntry[] }>('/api/v1/scraper/affixes');
  return Array.isArray(res.items) ? res.items : [];
}

export async function createAffixRule(pattern: string, kind: 'prefix' | 'suffix' | 'contains' = 'prefix'): Promise<void> {
  await transport.request('/api/v1/scraper/affixes', {
    method: 'POST',
    body: JSON.stringify({ pattern, kind, sample_filename: '' }),
  });
}

export async function autoDiscoverAffixRules(): Promise<{ ok: boolean; added: number; total_scanned: number; items: AffixRuleEntry[] }> {
  return transport.request('/api/v1/scraper/affixes/auto-discover', { method: 'POST', body: JSON.stringify({}) });
}

export async function deleteAffixRule(id: number): Promise<void> {
  await transport.request(`/api/v1/scraper/affixes/${id}`, { method: 'DELETE' });
}

export type DramaSniffMatchKind =
  | 'fill_gap'
  | 'new_episode'
  | 'bundle_with_new'
  | 'unknown'
  | 'owned'
  | 'clip';

export interface CreatorSniffItem {
  download_ticket?: string;
  uri: string;
  title: string;
  label?: string;
  protocol?: string;
  kind?: string;
  size_text?: string;
  file_size?: number;
  badges?: string[];
  score?: number;
  source?: string;
  format?: string;
  coverage_label?: string;
  match_kind?: DramaSniffMatchKind;
  match_label?: string;
  fills_gaps?: number[];
  new_episodes?: number[];
  overlap_count?: number;
  already_in_downloads?: boolean;
}

export function keepCreatorClue(item: CreatorSniffItem) {
  return transport.request<{state: 'wanted' | 'owned' | 'ignored' | 'deferred' | 'shared'; message: string}>(
    '/api/v1/pool/clues', {
      method: 'POST', body: JSON.stringify({ title: item.title || item.label || '', uri: item.uri }),
    },
  );
}

export interface CreatorSniffResponse {
  source_report?: import("@/components/media/DiscoverySources").SourceReport[];
  failed_sources?: string[];
  ok: boolean;
  creator_id?: number;
  creator_name: string;
  queries: string[];
  items: CreatorSniffItem[];
  note?: string;
}

export async function sniffCreatorResourcesV1(
  creatorId: number,
  limit = 20,
  publicSources?: string[],
): Promise<CreatorSniffResponse> {
  return transport.request(`/api/v1/creators/${creatorId}/sniff`, {
    method: 'POST',
    body: JSON.stringify({
      limit,
      ...(publicSources ? { public_sources: publicSources } : {}),
    }),
  });
}

export async function toggleCreatorSubscribeV1(
  creatorId: number,
  subscribed?: boolean,
): Promise<{ ok: boolean; creator_id: number; subscribed: boolean; pool_channel: string }> {
  return transport.request(`/api/v1/creators/${creatorId}/subscribe`, {
    method: 'POST',
    body: JSON.stringify(subscribed === undefined ? {} : { subscribed }),
  });
}

export async function fetchCreatorSubscriptionsV1(): Promise<{ ok: boolean; creator_ids: number[] }> {
  return transport.request('/api/v1/creators/subscriptions');
}

export interface CreatorDiscoverProfile {
  canonical_key: string;
  canonical_name: string;
  display_name: string;
  kind: string;
  platform: string;
  tier: string;
  aliases: string[];
  handles: string[];
  style_tags: string[];
  bio: string;
  signature_works: string[];
  recent_highlights?: string[];
  search_keywords: string[];
  owned_count: number;
  creator_id: number | null;
  avatar_url?: string;
  preview_images?: string[];
  visuals_ready?: boolean;
  subscribed?: boolean;
  match_score: number;
  match_reason: string;
  source?: 'plugin' | 'curated' | 'ai' | string;
  source_name?: string;
  source_plugin?: string;
  source_url?: string;
  trend_score?: number;
  trend_badge?: string;
  last_seen_at?: string;
  ready_release_count?: number;
  sample_releases?: CreatorSniffItem[];
}

export interface CreatorDiscoverSourceOption {
  key: string;
  label: string;
  count: number;
  kind?: string;
}

export interface CreatorDiscoverDirectorySources {
  portraits?: boolean;
  identity?: boolean;
  x?: boolean;
  bluesky?: boolean;
}

export interface CreatorDiscoverResponse {
  ok: boolean;
  items: CreatorDiscoverProfile[];
  total: number;
  has_more?: boolean;
  owned_total: number;
  unowned_total: number;
  plugin_total?: number;
  visuals_warming?: boolean;
  directory_sources?: CreatorDiscoverDirectorySources;
  styles: string[];
  categories: Array<{ key: string; label: string }>;
  sources?: CreatorDiscoverSourceOption[];
  user_taste_tags: string[];
}

export interface CreatorDiscoverSourcesInfo {
  ok: boolean;
  registered_plugins: Array<{ plugin_id: string; name?: string; description?: string }>;
  active_sources: CreatorDiscoverSourceOption[];
  last_refresh_at?: string;
  total_entries: number;
  visuals_cached_count: number;
  visuals_warming?: boolean;
  directory_sources?: CreatorDiscoverDirectorySources;
}

export async function fetchCreatorDiscoverV1(params?: {
  mode?: 'recommended' | 'hot' | 'recent' | 'following' | 'random';
  scope?: 'unowned' | 'owned' | 'all';
  category?: string;
  style?: string;
  source?: string;
  q?: string;
  only_unowned?: boolean;
  limit?: number;
  offset?: number;
}): Promise<CreatorDiscoverResponse> {
  const sp = new URLSearchParams();
  if (params?.mode) sp.set('mode', params.mode);
  if (params?.scope) sp.set('scope', params.scope);
  if (params?.category && params.category !== 'all') sp.set('category', params.category);
  if (params?.style) sp.set('style', params.style);
  if (params?.source && params.source !== 'all') sp.set('source', params.source);
  if (params?.q?.trim()) sp.set('q', params.q.trim());
  if (params?.only_unowned) sp.set('only_unowned', 'true');
  if (params?.limit) sp.set('limit', String(params.limit));
  if (params?.offset) sp.set('offset', String(params.offset));
  const qs = sp.toString();
  return transport.request(`/api/v1/creators/discover${qs ? `?${qs}` : ''}`);
}

export async function fetchCreatorDiscoverSourcesV1(): Promise<CreatorDiscoverSourcesInfo> {
  return transport.request('/api/v1/creators/discover/sources');
}

export async function setCreatorDiscoverDirectorySourceV1(
  source: 'portraits' | 'identity' | 'x' | 'bluesky',
  enabled: boolean,
): Promise<{ ok: boolean; source?: string; enabled?: boolean; directory_sources?: CreatorDiscoverDirectorySources }> {
  return transport.request('/api/v1/creators/discover/directory', {
    method: 'POST',
    body: JSON.stringify({ source, enabled }),
  });
}

export async function refreshCreatorDiscoverV1(payload?: {
  warm_visuals?: boolean;
  visual_limit?: number;
}): Promise<{
  ok: boolean;
  plugins_run: number;
  ingested: number;
  visuals_queued: number;
  source_reports?: Array<{ plugin_id: string; ok: boolean; count?: number; error?: string }>;
}> {
  return transport.request('/api/v1/creators/discover/refresh', {
    method: 'POST',
    body: JSON.stringify(payload || { warm_visuals: true, visual_limit: 16 }),
    timeoutMs: 90_000,
  });
}

export async function dismissDiscoveredCreatorV1(
  canonicalKey: string,
  dismissed = true,
): Promise<{ ok: boolean; canonical_key: string; dismissed: boolean }> {
  return transport.request(`/api/v1/creators/discover/${encodeURIComponent(canonicalKey)}/dismiss`, {
    method: 'POST',
    body: JSON.stringify({ dismissed }),
  });
}

export async function aiExpandCreatorDiscoverV1(payload: {
  style?: string;
  reference_name?: string;
  limit?: number;
}): Promise<{ ok: boolean; added: number; items: CreatorDiscoverProfile[]; total_extra?: number; detail?: string }> {
  return transport.request('/api/v1/creators/discover/ai-expand', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 90_000,
  });
}

export async function sniffDiscoveredCreatorV1(payload: {
  public_sources?: string[];
  name: string;
  aliases?: string[];
  handles?: string[];
  limit?: number;
}): Promise<CreatorSniffResponse> {
  return transport.request('/api/v1/creators/discover/sniff', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function subscribeDiscoveredCreatorV1(payload: {
  canonical_name: string;
  display_name?: string;
  kind?: string;
  platform?: string;
  aliases?: string[];
  handles?: string[];
  bio?: string;
  subscribed?: boolean;
}): Promise<{ ok: boolean; creator_id: number; subscribed: boolean; pool_channel?: string }> {
  return transport.request('/api/v1/creators/discover/subscribe', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

// --- 6. Smart Quality Wash-Up & Recycle Bin ---
export interface QualitySourceEntry {
  source_id: number;
  library_key?: string;
  library_name?: string;
  file_path: string;
  file_size: number;
  disc_part?: string;
  marks?: string[];
  quality_score?: number;
  quality_label?: string;
  is_strm?: boolean;
  is_cloud_mount?: boolean;
  read_only?: boolean;
  mount_read_only?: boolean;
  can_recycle_direct?: boolean;
}

export interface QualityRedundantGroup {
  canonical_key: string;
  number?: string;
  title?: string;
  keep_best?: QualitySourceEntry;
  redundant: QualitySourceEntry[];
  reclaimable_bytes?: number;
  wash_reason?: 'duplicate_same_tier' | 'quality_upgrade' | string;
  same_library?: boolean;
  is_cross_storage_backup?: boolean;
  can_recycle_direct?: boolean;
  has_readonly_or_cloud?: boolean;
  library_names?: string[];
  protected_by_plugin?: string;
  protected_reason?: string;
}

export interface QualityRedundantSummary {
  duplicate_same_tier_groups: number;
  quality_upgrade_groups: number;
  local_writable_groups: number;
  cloud_or_readonly_groups: number;
  cross_storage_backup_groups?: number;
  plugin_protected_groups?: number;
}

export async function fetchQualityRedundant(includeProtected = false): Promise<{
  duplicate_groups: number;
  reclaimable_gb: number;
  reclaimable_bytes?: number;
  plugin_protected_count?: number;
  summary?: QualityRedundantSummary;
  groups: QualityRedundantGroup[];
}> {
  const qs = includeProtected ? '?include_protected=true' : '';
  const raw = await transport.request<Record<string, unknown>>(`/api/v1/quality/redundant${qs}`);
  const rawGroups = Array.isArray(raw.groups) ? (raw.groups as Array<Record<string, unknown>>) : [];
  const groups: QualityRedundantGroup[] = rawGroups.map((g) => {
    const red = Array.isArray(g.redundant)
      ? (g.redundant as QualitySourceEntry[])
      : Array.isArray(g.candidates)
        ? (g.candidates as QualitySourceEntry[])
        : [];
    return {
      canonical_key: String(g.canonical_key || ''),
      number: typeof g.number === 'string' ? g.number : String(g.canonical_key || ''),
      title: typeof g.title === 'string' ? g.title : '',
      keep_best: (g.keep_best ?? g.keep) as QualitySourceEntry | undefined,
      redundant: red,
      reclaimable_bytes: Number(g.reclaimable_bytes ?? 0),
      wash_reason: typeof g.wash_reason === 'string' ? g.wash_reason : 'quality_upgrade',
      same_library: Boolean(g.same_library),
      is_cross_storage_backup: Boolean(g.is_cross_storage_backup),
      can_recycle_direct: Boolean(g.can_recycle_direct),
      has_readonly_or_cloud: Boolean(g.has_readonly_or_cloud),
      library_names: Array.isArray(g.library_names) ? (g.library_names as string[]) : [],
      protected_by_plugin: typeof g.protected_by_plugin === 'string' ? g.protected_by_plugin : undefined,
      protected_reason: typeof g.protected_reason === 'string' ? g.protected_reason : undefined,
    };
  });
  return {
    duplicate_groups: Number(raw.duplicate_groups ?? groups.length),
    reclaimable_gb: Number(raw.reclaimable_gb ?? 0),
    reclaimable_bytes: Number(raw.reclaimable_bytes ?? 0),
    plugin_protected_count: Number(raw.plugin_protected_count ?? 0),
    summary: raw.summary as QualityRedundantSummary | undefined,
    groups,
  };
}

export async function recycleRedundantSource(sourceId: number, reason = 'smart_washup'): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/quality/recycle', {
    method: 'POST',
    body: JSON.stringify({ source_id: sourceId, confirmed: true, reason }),
  });
}

export async function recycleRedundantBatch(
  sourceIds: number[],
  reason = 'smart_washup_batch',
): Promise<{
  ok: boolean;
  requested: number;
  recycled_count: number;
  read_only_count: number;
  mount_unavailable_count: number;
  error_count: number;
  freed_bytes: number;
  freed_gb: number;
  sample_errors?: string[];
}> {
  return transport.request('/api/v1/quality/recycle-batch', {
    method: 'POST',
    body: JSON.stringify({ source_ids: sourceIds, confirmed: true, reason }),
    timeoutMs: 120000,
  });
}

export function buildQualityExportUrl(params?: {
  sourceIds?: number[];
  libraryKey?: string;
  washReason?: string;
}): string {
  const sp = new URLSearchParams();
  if (params?.sourceIds?.length) sp.set('source_ids', params.sourceIds.join(','));
  if (params?.libraryKey) sp.set('library_key', params.libraryKey);
  if (params?.washReason) sp.set('wash_reason', params.washReason);
  const qs = sp.toString();
  return transport.resolveMediaUrl(`/api/v1/quality/redundant/export${qs ? `?${qs}` : ''}`);
}

export async function fetchRecycleBin(): Promise<{ items: Array<Record<string, unknown>>; total: number }> {
  return transport.request('/api/v1/quality/recycle-bin');
}

export async function restoreRecycledFile(recycleId: number): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/quality/recycle-bin/${recycleId}/restore`, {
    method: 'POST',
    body: '{}',
  });
}

// --- 7. Local File Organizer (Dry-Run + Execute + One-Click Rollback) ---
export async function fetchOrganizerPolicies(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/organizer/policies');
  return Array.isArray(res.items) ? res.items : [];
}

export async function saveOrganizerPolicy(libraryKey: string, policy: Record<string, unknown>): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/organizer/policies/${encodeURIComponent(libraryKey)}`, {
    method: 'PUT',
    body: JSON.stringify(policy),
  });
}

export async function previewOrganizer(libraryKey: string, limit = 50): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/organizer/preview', {
    method: 'POST',
    body: JSON.stringify({ library_key: libraryKey, limit }),
  });
}

export async function executeOrganizer(libraryKey: string, token: string, sourceIds: number[], limit = 50): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/organizer/execute', {
    method: 'POST',
    body: JSON.stringify({ library_key: libraryKey, limit, token, source_ids: sourceIds }),
    timeoutMs: 120000,
  });
}

export async function fetchOrganizerLedger(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/organizer/ledger');
  return Array.isArray(res.items) ? res.items : [];
}

export async function rollbackOrganizerBatch(batchId: string): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/organizer/batches/${encodeURIComponent(batchId)}/rollback`, {
    method: 'POST',
    body: '{}',
  });
}

// --- 8. Multi-Channel Subscription Pool + Swipe Decision + Tombstones + Magnet/ED2K Sniffer ---
export type WaitTargetEdition = '' | 'cracked' | 'ltx' | 'uncensored';

export interface WaitTarget {
  require_local: boolean;
  min_resolution: 0 | 720 | 1080 | 2160;
  subtitled: boolean;
  min_edition?: WaitTargetEdition;
}

export function setPoolTarget(itemId: number, target: WaitTarget | null, autoDownload?: boolean) {
  const payload: Record<string, unknown> = { target };
  if (autoDownload !== undefined) payload.auto_download = autoDownload;
  return transport.request<{ state: 'wanted' | 'fulfilled'; target_met: boolean; target_online: boolean }>(
    '/api/v1/pool/items/' + itemId + '/target',
    { method: 'PUT', body: JSON.stringify(payload) },
  );
}

export interface PoolSniffResult {
  ok: boolean;
  item_id: number;
  canonical_key: string;
  items: Array<{
    uri: string;
    kind?: string;
    protocol?: string;
    score?: number;
    quality_score?: number;
    label?: string;
    title?: string;
    size_text?: string;
    badges?: string[];
    marks?: string[];
    version_key?: string;
    version_label?: string;
  }>;
  available_marks?: string[];
  cracked_resource_count?: number;
  matching_resource_count?: number;
  resource_state?: 'ready' | 'edition_missing' | 'upcoming' | 'searched_empty' | 'unsearched';
  sniffed_at?: string;
  skipped_unreleased?: boolean;
  failed_sources?: SniffSource[];
}

export function sniffPoolItem(itemId: number): Promise<PoolSniffResult> {
  return transport.request<PoolSniffResult>(`/api/v1/pool/items/${itemId}/sniff`, {
    method: 'POST',
    body: '{}',
    timeoutMs: 35000,
  });
}

export interface WantedRecheckResult {
  ok: boolean;
  checked: number;
  newly_matched: number;
  still_waiting: number;
  skipped_cooldown: number;
  results?: Array<{
    item_id: number;
    canonical_key: string;
    found: number;
    matching_count: number;
    resource_state: string;
  }>;
}

export function recheckWantedPool(limit = 6): Promise<WantedRecheckResult> {
  return transport.request<WantedRecheckResult>('/api/v1/pool/wanted/recheck', {
    method: 'POST',
    body: JSON.stringify({ limit }),
    timeoutMs: 60000,
  });
}

export interface WantedDispatchReadyResult {
  ok: boolean;
  dispatched: number;
  skipped: number;
  failed: number;
  total_candidates: number;
  has_more?: boolean;
  skip_reasons?: Record<string, number>;
  missing_route_protocols?: string[];
  preview_note?: string;
  message?: string;
}

export function dispatchReadyWantedPool(options: {
  itemIds?: number[];
  limit?: number;
  provider?: string;
} = {}): Promise<WantedDispatchReadyResult> {
  const payload: Record<string, unknown> = {
    limit: options.limit ?? 50,
  };
  if (options.itemIds !== undefined) payload.item_ids = options.itemIds;
  if (options.provider) payload.provider = options.provider;
  return transport.request<WantedDispatchReadyResult>('/api/v1/pool/wanted/dispatch-ready', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 120000,
  });
}

export interface PoolIntakeSyncResult {
  ok: boolean;
  kind: 'plugin_job' | 'actor_radar';
  job_id?: string;
  actor_name?: string;
  summary?: string;
  error?: string;
  last_sync_at?: string;
  last_ok_at?: string;
  schedule_mode?: string;
  sla_minutes?: number;
  state?: string;
  health?: SourceSyncHealth;
}

export function syncPoolIntakeFeed(payload: {
  job_id?: string;
  actor_name?: string;
  schedule_mode?: 'immediate' | 'night_only' | 'manual';
  sla_minutes?: number;
  run_now?: boolean;
}): Promise<PoolIntakeSyncResult> {
  return transport.request<PoolIntakeSyncResult>('/api/v1/pool/intake/sync', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 90000,
  });
}

export interface PoolItem {
  source_label?: string;
  payload?: {links?: string[]; title?: string; feed_name?: string};
  wait_target?: WaitTarget | null;
  origins?: string[];
  delivery?: {state: 'sent' | 'failed' | 'unknown' | 'sending'; message: string; can_retry: boolean};
  clue_notes?: string[];
  target_met?: boolean;
  target_online?: boolean;
  owned?: boolean;
  is_online?: boolean;
  has_local?: boolean;
  cloud_only?: boolean;
  local_online?: boolean;
  matched_item_id?: number;
  matched_source_id?: number;
  id: number;
  canonical_key: string;
  number: string;
  title?: string;
  actor_name?: string;
  cover?: string;
  source_channel: string;
  state: string;
  upgrade_available?: boolean | number;
  owned_summary?: string;
  owned_marks?: string[];
  links?: Array<{ uri: string; kind?: string; score?: number; label?: string; size_text?: string }>;
  release_date?: string;
  created_at?: string;
}

export async function fetchPoolItems(params: {
  gap_actor?: number;
  discovered_after?: string;
  release_window?: string;
  source_channel?: string;
  state?: string;
  limit?: number;
  offset?: number;
  search?: string;
  actor_id?: number;
} = {}): Promise<{ items: PoolItem[]; total: number; counts: Record<string, number>;
  ready_wanted_count?: number;
  source_counts?: Record<string, number>;
  scope?: { actor: string; total: number; visible: number; folded: number; excluded: number } | null;
  legacy_sources?: { matched: number; unconfirmed: number }; has_more: boolean }> {
  const sp = new URLSearchParams();
  if (params.source_channel) sp.set('source_channel', params.source_channel);
  if (params.search) sp.set('search', params.search);
  if (params.offset) sp.set('offset', String(params.offset));
  if (params.state) sp.set('state', params.state);
  if (params.limit) sp.set('limit', String(params.limit));
  if (params.actor_id && params.actor_id > 0) sp.set('actor_id', String(params.actor_id));
  if (params.gap_actor !== undefined) sp.set('gap_actor', String(params.gap_actor));
  if (params.discovered_after) sp.set('discovered_after', params.discovered_after);
  if (params.release_window) sp.set('release_window', params.release_window);
  return transport.request(`/api/v1/pool/items?${sp.toString()}`);
}

export async function decidePoolItem(
  itemId: number,
  decision: 'want' | 'tombstone' | 'defer' | 'wanted' | 'ignored' | 'skipped' | 'deferred',
  reason = '',
): Promise<Record<string, unknown>> {
  const mapped: 'want' | 'tombstone' | 'defer' =
    decision === 'wanted' || decision === 'want'
      ? 'want'
      : decision === 'ignored' || decision === 'tombstone'
        ? 'tombstone'
        : 'defer';
  return transport.request(`/api/v1/pool/items/${itemId}/decide`, {
    method: 'POST',
    body: JSON.stringify({ decision: mapped, reason }),
  });
}

export type RadarKind = 'actor' | 'studio' | 'series' | 'director' | 'keyword' | 'anime' | 'creator';
export type CreatableRadarKind = Exclude<RadarKind, 'creator'>;
export type RadarSyncStatus = 'never' | 'ok' | 'error';

export interface RadarSubscription {
  coverage?: import('@/types/amane').RadarCoverage | null;
  aliases?: string[];
  baseline_date?: string;
  id: number;
  kind: RadarKind;
  target_value: string;
  mode: 'new_only' | 'full_backfill';
  legacy_follow?: boolean;
  last_sync?: string | null;
  last_attempt?: string | null;
  last_status?: RadarSyncStatus | string | null;
  last_error?: string | null;
  last_fetched?: number | null;
  last_added?: number | null;
  last_sources?: string[] | string | null;
}

export async function fetchRadarSubscriptions(): Promise<RadarSubscription[]> {
  const res = await transport.request<{ items?: RadarSubscription[] }>('/api/v1/radar/subscriptions');
  return Array.isArray(res.items) ? res.items : [];
}

export async function createRadarSubscription(payload: {
  kind: CreatableRadarKind;
  target_value: string;
  mode: RadarSubscription['mode'];
}) {
  const res = await transport.request<{ ok: boolean; subscription: RadarSubscription; error?: string }>('/api/v1/radar/subscriptions', {
    method: 'POST', body: JSON.stringify(payload), timeoutMs: 60000,
  });
  if (res.ok === false) throw new Error(res.error || '未能保存订阅，请检查名称后重试');
  return res.subscription;
}

export async function deleteRadarSubscription(id: number) {
  const res = await transport.request<{ ok: boolean; deleted: boolean }>(`/api/v1/radar/subscriptions/${id}`, { method: 'DELETE' });
  if (res.ok === false || res.deleted === false) throw new Error('订阅已变更，请刷新列表后重试');
}

export async function triggerRadarSyncV1() {
  const res = await transport.request<{
    ok: boolean;
    error?: string;
    actors_checked: number;
    discovered: number;
    enqueued_to_pool: number;
    failed?: number;
  }>('/api/v1/radar/sync', { method: 'POST', timeoutMs: 120000 });
  if (res.ok === false || ![res.actors_checked, res.discovered, res.enqueued_to_pool].every(Number.isFinite)) {
    throw new Error(res.error || '没有收到完整巡检结果，请稍后刷新雷达');
  }
  return res;
}

export async function importPoolBatch(
  items: Array<{ number?: string; body?: string; title?: string; links?: string[]; state?: string }>,
  sourceChannel: string,
) {
  return transport.request<{
    ok: boolean; inserted_new: number; upgrade_available: number; skipped_channel_disabled?: boolean;
    skipped_owned: number; skipped_tombstone: number; skipped_filtered: number;
  }>('/api/v1/pool/import-batch', {
    method: 'POST',
    body: JSON.stringify({ source_channel: sourceChannel, items }),
  });
}

export async function fetchPoolTombstones(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/pool/tombstones');
  return Array.isArray(res.items) ? res.items : [];
}

export async function restoreTombstone(canonicalKey: string): Promise<void> {
  await transport.request(`/api/v1/pool/tombstones/${encodeURIComponent(canonicalKey)}/restore`, {
    method: 'POST',
    body: '{}',
  });
}

export type FileCandidate = {
  id: number; version: string; owner_id: number; number: string; title: string; file: string;
  library: string; size: number; duration: number; is_strm: boolean; assigned: boolean;
};

export function findLibraryFiles(itemId: number, q: string, offset: number) {
  const query = new URLSearchParams({ q, offset: String(offset) });
  return transport.request<{ target: string; items: FileCandidate[]; more: boolean; assigned: FileCandidate[] }>(
    `/api/v1/catalog/items/${itemId}/files?${query}`,
  );
}

export function assignLibraryFile(itemId: number, target: string, file: FileCandidate, undo: boolean) {
  return transport.request<{ ok: true; item_id: number; old_item_id: number }>(
    `/api/v1/catalog/items/${itemId}/files`,
    { method: 'POST', body: JSON.stringify({ target, source_id: file.id, version: file.version, undo }) },
  );
}

/* =========================================================================
 * Source Correction (识别错了？一键纠错与精确撤销)
 * ========================================================================= */

export interface SourceCorrectionCreatorRef {
  id: number;
  name: string;
  creator_kind?: string;
}

export interface SourceCorrectionSourceInfo {
  id: number;
  item_id: number;
  canonical_key: string;
  title: string;
  number: string;
  content_type: string;
  file_name: string;
  folder_name: string;
  library_key: string;
  library_name: string;
  file_size: number;
  duration_sec: number;
  version: string;
  is_online: boolean;
  is_strm: boolean;
  manual_assigned: boolean;
  version_count_on_item: number;
  item_stamp: string;
}

export interface SourceCorrectionContextResponse {
  ok: boolean;
  source: SourceCorrectionSourceInfo;
  current_creators: SourceCorrectionCreatorRef[];
  suggested_term: string;
  siblings_summary: {
    total_other_files: number;
    distinct_other_items: number;
    has_mixed_creators: boolean;
    folder_label: string;
  };
}

export interface SourceCorrectionWorkCandidate {
  item_id: number;
  canonical_key: string;
  number: string;
  title: string;
  content_type: string;
  poster_url: string;
  source_count: number;
  impact_text: string;
}

export interface SourceCorrectionCreatorCandidate {
  creator_id: number;
  name: string;
  aliases: string[];
  creator_kind: string;
  item_count: number;
  impact_text: string;
}

export interface SourceCorrectionSibling {
  source_id: number;
  item_id: number;
  title: string;
  file_name: string;
  poster_url: string;
  current_creators: Array<{ id: number; name: string }>;
  protected: boolean;
  protected_reason: string;
  item_stamp: string;
  source_version: string;
}

export interface SourceCorrectionPreviewResponse {
  ok: boolean;
  source_version: string;
  item_stamp: string;
  parsed_number: string;
  multi_version_warning: string;
  work_candidates: SourceCorrectionWorkCandidate[];
  creator_candidates: SourceCorrectionCreatorCandidate[];
  can_create_creator: {
    allowed: boolean;
    clean_name: string;
    reason: string;
  };
  siblings?: SourceCorrectionSibling[];
  folder_package_key: string;
  can_save_folder_rule: boolean;
}

export interface SourceCorrectionApplyPayload {
  action: 'move_to_work' | 'set_creator';
  source_version: string;
  item_stamp?: string;
  target_item_id?: number;
  target_creator_id?: number;
  create_creator_name?: string;
  replace_creator_id?: number | null;
  extra_item_ids?: number[];
  extra_item_stamps?: Record<string, string>;
  save_folder_rule?: boolean;
}

export interface SourceCorrectionApplyResponse {
  ok: boolean;
  op_id: number;
  changed_items: number;
  protected_items: number;
  unselected_items: number;
  receipt_text: string;
  target_url: string;
}

export async function fetchSourceCorrectionContextV1(sourceId: number): Promise<SourceCorrectionContextResponse> {
  return transport.request(`/api/v1/catalog/sources/${sourceId}/correction-context`);
}

export async function previewSourceCorrectionV1(
  sourceId: number,
  payload: { term: string; include_siblings?: boolean; replace_creator_id?: number | null },
): Promise<SourceCorrectionPreviewResponse> {
  return transport.request(`/api/v1/catalog/sources/${sourceId}/correction-preview`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function applySourceCorrectionV1(
  sourceId: number,
  payload: SourceCorrectionApplyPayload,
): Promise<SourceCorrectionApplyResponse> {
  return transport.request(`/api/v1/catalog/sources/${sourceId}/correction-apply`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function undoSourceCorrectionV1(
  opId: number,
): Promise<{ ok: boolean; op_id: number; receipt_text: string }> {
  return transport.request(`/api/v1/catalog/corrections/${opId}/undo`, {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

/* =========================================================================
 * Short Dramas Unified Hub (短剧独立频道：在看片库 + 热门短剧 + 追更动态)
 * ========================================================================= */

export interface DramaLibraryVersion {
  item_id: number;
  source_id: number;
  file_key: string;
  canonical_key: string;
  label: string;
  online: boolean;
  position: number;
  duration: number;
  finished: boolean;
  episode_label: string;
  where: string;
  unread: boolean;
}

export interface DramaLibraryEpisode {
  season: number;
  number: number;
  label: string;
  missing: boolean;
  listed?: boolean;
  versions: DramaLibraryVersion[];
}

export interface DramaLibraryItem {
  key: string;
  title: string;
  revision: string;
  following: boolean;
  unread: number;
  total: number;
  available: number;
  missing: string;
  note: string;
  poster_url?: string;
  plot?: string;
  year?: string;
  genre?: string;
  alias?: string;
  basis?: string;
  listed?: number;
  status?: string;
  directory_key?: string;
  resume: DramaLibraryVersion | null;
  next: DramaLibraryVersion | null;
  first: DramaLibraryVersion | null;
  episodes: DramaLibraryEpisode[];
}

export interface DramaHubSourceRef {
  key: string;
  source: string;
  source_name: string;
  status: string;
  episode_count: number;
  reference: boolean;
}

export interface DramaHubCard {
  key: string;
  merged_keys: string[];
  title: string;
  poster_url: string;
  cover_state: string;
  status: string;
  reported: number;
  complete: boolean;
  rank: number;
  sources: DramaHubSourceRef[];
  episodes: Array<{ number: number; season?: number; page_url?: string }>;
  following: boolean;
  following_key: string;
  revision: number;
  new_numbers: number[];
  unread: number;
  local_key: string;
  local_available: number;
  local_total: number;
  local_missing: string;
  local_resume: DramaLibraryVersion | null;
}

export interface DramaBoardSummary {
  source: string;
  name: string;
  count: number;
  checking?: boolean;
  checked_at?: string;
  warning?: string;
  issue?: string;
  retry?: string;
  cover_missing?: number;
  cover_retryable?: number;
  cover_pending?: boolean;
}

export interface DramaHubResponse {
  ok: boolean;
  library_items: DramaLibraryItem[];
  library_unread: number;
  hot_items: DramaHubCard[];
  hot_total: number;
  updates: DramaHubCard[];
  updates_unread: number;
  boards_meta: {
    active: boolean | null;
    enabled: boolean;
    checking: boolean;
    total_boards: number;
    healthy_boards: number;
    warning_boards: number;
    can_manage: boolean;
    supports_site_rules: boolean;
    custom_feeds_count: number;
    boards: DramaBoardSummary[];
  };
}

export async function fetchDramaHubV1(params?: {
  filter?: 'all' | 'serial' | 'complete' | 'following' | 'owned';
  sort?: 'hot' | 'recent' | 'random';
  q?: string;
}): Promise<DramaHubResponse> {
  const sp = new URLSearchParams();
  if (params?.filter && params.filter !== 'all') sp.set('filter', params.filter);
  if (params?.sort && params.sort !== 'hot') sp.set('sort', params.sort);
  if (params?.q?.trim()) sp.set('q', params.q.trim());
  const qs = sp.toString();
  return transport.request(`/api/v1/short-dramas/hub${qs ? `?${qs}` : ''}`, { cache: 'no-store' });
}

export async function renameDramaSeriesV1(
  key: string,
  newTitle: string,
): Promise<{ ok: boolean; old_key: string; new_key: string; title: string; updated_items: number }> {
  return transport.request('/api/v1/short-dramas/library/rename', {
    method: 'POST',
    body: JSON.stringify({ key, new_title: newTitle }),
  });
}

export async function toggleLocalDramaFollowV1(key: string, enabled: boolean) {
  return transport.request('/api/v1/short-dramas/library/follow', {
    method: 'POST',
    body: JSON.stringify({ key, enabled }),
  });
}

export async function markLocalDramaSeenV1(key: string, revision: string) {
  return transport.request('/api/v1/short-dramas/library/seen', {
    method: 'POST',
    body: JSON.stringify({ key, revision }),
  });
}

export async function toggleCatalogDramaFollowV1(key: string, enabled: boolean) {
  return transport.request('/api/v1/short-dramas/catalog/follow', {
    method: 'POST',
    body: JSON.stringify({ key, enabled }),
  });
}

export async function markCatalogDramaSeenV1(key: string, revision: number) {
  return transport.request('/api/v1/short-dramas/catalog/seen', {
    method: 'POST',
    body: JSON.stringify({ key, revision }),
  });
}

export async function inspectCatalogDramaEpisodesV1(key: string, refresh = true) {
  return transport.request('/api/v1/short-dramas/catalog/episodes', {
    method: 'POST',
    body: JSON.stringify({ key, refresh }),
  });
}

export async function refreshDramaBoardsV1() {
  return transport.request('/api/v1/short-dramas/catalog/refresh', {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

export async function toggleDramaBoardsEnabledV1(enabled: boolean) {
  return transport.request('/api/v1/short-dramas/catalog/setting', {
    method: 'POST',
    body: JSON.stringify({ enabled }),
  });
}

export async function retryDramaBoardV1(payload: {
  source: string;
  covers_only?: boolean;
  cover_key?: string;
}) {
  return transport.request('/api/v1/short-dramas/catalog/retry', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export interface LocalDramaSniffSummary {
  key: string;
  title: string;
  total: number;
  available: number;
  missing: string;
  max_episode: number;
  suggested_folder: string;
}

export interface LocalDramaSniffResponse extends CreatorSniffResponse {
  local_summary?: LocalDramaSniffSummary;
}

export async function sniffDramaResourcesV1(payload: {
  title: string;
  series_key?: string;
  public_sources?: string[];
  limit?: number;
}): Promise<LocalDramaSniffResponse> {
  return transport.request('/api/v1/short-dramas/catalog/sniff', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function sniffLocalDramaResourcesV1(payload: {
  key: string;
  title?: string;
  public_sources?: string[];
  limit?: number;
}): Promise<LocalDramaSniffResponse> {
  return transport.request('/api/v1/short-dramas/library/sniff', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchLocalDramasV1(): Promise<{ items: DramaLibraryItem[]; unread: number }> {
  return transport.request('/api/v1/short-dramas/library', { cache: 'no-store' });
}

export interface SniffLinkItem {
  uri: string;
  kind?: string;
  protocol?: string;
  score?: number;
  quality_score?: number;
  label?: string;
  title?: string;
  size_text?: string;
  file_size?: number;
  badges?: string[];
  marks?: string[];
  version_key?: string;
  version_label?: string;
}

export type SniffSource = 'javdb' | 'javbus' | 'sukebei' | 'bt4g';

export interface SniffSourceStatus {
  source?: string;
  status?: number;
  found?: number;
  error?: string;
  empty?: boolean;
  matched?: boolean;
}

export async function sniffLinksForItem(canonicalKey: string, active = false, source?: SniffSource): Promise<{
  failed_sources?: SniffSource[];
  sources_checked?: SniffSourceStatus[];
  links?: SniffLinkItem[];
  items?: SniffLinkItem[];
  top_resources?: SniffLinkItem[];
  skipped_unreleased?: boolean;
}> {
  if (active) {
    return transport.request(`/api/v1/ingest/sniff/${encodeURIComponent(canonicalKey)}/active${source ? '?source=' + source : ''}`, {
      method: 'POST',
      body: '{}',
      timeoutMs: 30000,
    });
  }
  return transport.request(`/api/v1/ingest/sniff/${encodeURIComponent(canonicalKey)}`);
}

export async function pasteLinksForItem(canonicalKey: string, rawText: string): Promise<{
  ok: boolean;
  canonical_key: string;
  saved: number;
  top_resources?: SniffLinkItem[];
  links?: SniffLinkItem[];
  items?: SniffLinkItem[];
  all_items?: SniffLinkItem[];
  conflicting_codes?: string[];
}> {
  return transport.request('/api/v1/ingest/sniff', {
    method: 'POST',
    body: JSON.stringify({
      canonical_key: canonicalKey,
      raw_text: rawText,
      manual_paste: true,
    }),
  });
}

// --- 9. Plugins Marketplace (Schema-driven Form Rendering) & Native MCP & Sessions ---
export interface PluginDescriptor {
  removal_revision?: string;
  id: string;
  purposes?: string[];
  auto_purposes?: string[];
  purpose_override?: string[];
  plugin_id?: string;
  name: string;
  version: string;
  slot: string;
  description?: string;
  author?: string;
  status?: string;
  last_error?: string;
  source_type?: string;
  enabled: boolean;
  healthy?: boolean;
  error?: string;
  config?: Record<string, unknown>;
  config_schema?: {
    type?: string;
    properties?: Record<
      string,
      {
        type?: string;
        title?: string;
        description?: string;
        default?: unknown;
        enum?: string[];
        format?: string;
      }
    >;
  };
  actions?: Array<{ id: string; label: string; placement?: string; mount?: string; requires_admin?: boolean; delivery?: boolean }>;
  manifest?: Record<string, unknown>;
}

export type PluginAction = { plugin_id: string; id: string; label: string; delivery?: boolean; requires_admin?: boolean; placement?: string; mount?: string };

export type RemovedPlugin = { id: string; name: string; version: string; source_type: string; revision: string };

export function changePluginInstallation(id: string, revision: string, restore: boolean) {
  return transport.request<{ ok: boolean }>(`/api/v1/plugins/${encodeURIComponent(id)}/installation`, {
    method: 'POST', body: JSON.stringify({ revision, restore, confirm: true }),
  });
}

export async function fetchPlugins(): Promise<{ items: PluginDescriptor[]; removed?: RemovedPlugin[]; purpose_options?: Array<{ id: string; label: string }>; summary?: Record<string, unknown> & { actions?: PluginAction[] } }> {
  return transport.request('/api/v1/plugins');
}

export async function updatePluginPurposes(pluginId: string, purposes: string[]): Promise<{ ok: boolean }> {
  return transport.request(`/api/v1/plugins/${encodeURIComponent(pluginId)}/purposes`, {
    method: 'PUT',
    body: JSON.stringify({ purposes }),
  });
}

export async function updatePluginConfig(
  pluginId: string,
  payload: { enabled?: boolean; config?: Record<string, unknown> },
): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/plugins/${encodeURIComponent(pluginId)}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export async function reloadPlugins(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/plugins/reload', { method: 'POST', body: '{}' });
}

export async function runPluginAction(
  pluginId: string,
  actionId: string,
  payload: Record<string, unknown> = {},
  expected?: { expected_version: string; expected_user_id: number },
): Promise<Record<string, unknown>> {
  return transport.request(
    `/api/v1/plugins/${encodeURIComponent(pluginId)}/actions/${encodeURIComponent(actionId)}`,
    {
      method: 'POST',
      body: JSON.stringify({ payload, ...expected }),
    },
  );
}

export async function fetchMcpInfo(): Promise<Record<string, unknown>> {
  return transport.request('/mcp/info');
}

interface McpSettings { ok: boolean; allow_plugin_write: boolean; env_locked: boolean; revision?: string }

export async function fetchMcpSettings(): Promise<McpSettings> {
  return transport.request('/api/v1/mcp/settings');
}

export async function updateMcpSettings(
  allow_plugin_write: boolean, previous?: string,
): Promise<McpSettings> {
  return transport.request('/api/v1/mcp/settings', {
    method: 'PUT',
    body: JSON.stringify({ allow_plugin_write, previous }),
  });
}

export interface DeviceSessionItem {
  session_ref: string;
  session_id?: string;
  user_id: number;
  username?: string;
  display_name?: string;
  avatar_url?: string;
  role?: string;
  device_name: string;
  device_type: string;
  ip: string;
  user_agent?: string;
  created_at: string;
  last_seen_at?: string;
  expires_at?: string;
  revoked_at?: string;
  is_active?: boolean;
  is_disabled?: boolean;
}

export async function fetchAuthSessions(): Promise<DeviceSessionItem[]> {
  const res = await transport.request<{ items?: DeviceSessionItem[] }>('/api/v1/auth/sessions');
  return Array.isArray(res.items) ? res.items : [];
}

export async function revokeAuthSession(sessionRef: string): Promise<void> {
  await transport.request(`/api/v1/auth/sessions/${encodeURIComponent(sessionRef)}`, { method: 'DELETE' });
}

// --- 9b. Emby-Grade Multi-User Auth Picker, Admin RBAC & Self-Service ---
export async function fetchPublicUsers(): Promise<{
  items: PublicLoginUser[];
  hidden_reason: string;
}> {
  const res = await transport.request<{ items?: PublicLoginUser[]; hidden_reason?: string }>(
    '/api/v1/auth/public-users',
    { timeoutMs: 5000, skipAuth: true },
  );
  return {
    items: Array.isArray(res.items) ? res.items : [],
    hidden_reason: String(res.hidden_reason || ''),
  };
}

export async function fetchAdminUsers(): Promise<AdminUserRecord[]> {
  const res = await transport.request<{ items?: AdminUserRecord[] }>('/api/v1/users');
  return Array.isArray(res.items) ? res.items : [];
}

export async function createAdminUser(payload: {
  username: string;
  password: string;
  role?: 'admin' | 'viewer';
  display_name?: string;
  avatar_url?: string;
  is_disabled?: boolean;
  hidden_on_login?: boolean;
  allowed_library_ids?: string[] | null;
  can_download?: boolean;
  can_use_ai?: boolean;
  ai_daily_budget_usd?: number | null;
  can_cast?: boolean;
  can_edit_meta?: boolean;
  max_concurrent_sessions?: number;
}): Promise<AdminUserRecord> {
  const res = await transport.request<{ ok?: boolean; user: AdminUserRecord }>('/api/v1/users', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return res.user;
}

export async function updateAdminUser(
  userId: number,
  patch: Partial<{
    role: 'admin' | 'viewer';
    display_name: string;
    avatar_url: string;
    is_disabled: boolean;
    hidden_on_login: boolean;
    allowed_library_ids: string[] | null;
    can_download: boolean;
    can_use_ai: boolean;
    ai_daily_budget_usd: number | null;
    can_cast: boolean;
    can_edit_meta: boolean;
    max_concurrent_sessions: number;
  }>,
): Promise<AdminUserRecord> {
  const res = await transport.request<{ ok?: boolean; user: AdminUserRecord }>(`/api/v1/users/${userId}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  });
  return res.user;
}

export async function deleteAdminUser(userId: number): Promise<void> {
  await transport.request(`/api/v1/users/${userId}`, { method: 'DELETE' });
}

export async function resetAdminUserPassword(
  userId: number,
  newPassword: string,
  revokeSessions = true,
): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/users/${userId}/reset-password`, {
    method: 'POST',
    body: JSON.stringify({ new_password: newPassword, revoke_sessions: revokeSessions }),
  });
}

export async function setAdminUserDisabled(userId: number, disabled: boolean): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/users/${userId}/disable`, {
    method: 'POST',
    body: JSON.stringify({ disabled }),
  });
}

export async function fetchAdminSessions(activeOnly = true): Promise<DeviceSessionItem[]> {
  const res = await transport.request<{ items?: DeviceSessionItem[] }>(
    `/api/v1/admin/sessions?active_only=${activeOnly ? 'true' : 'false'}`,
  );
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchAuthSettings(): Promise<AuthSecuritySettings> {
  const res = await transport.request<{ ok?: boolean; settings?: AuthSecuritySettings }>('/api/v1/admin/auth-settings');
  return (
    res.settings || {
      hide_users_on_wan: true,
      hide_all_public_users: false,
      session_limit_policy: 'evict_oldest',
    }
  );
}

export async function updateAuthSettings(patch: Partial<AuthSecuritySettings>): Promise<AuthSecuritySettings> {
  const res = await transport.request<{ ok?: boolean; settings?: AuthSecuritySettings }>('/api/v1/admin/auth-settings', {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
  return (
    res.settings || {
      hide_users_on_wan: true,
      hide_all_public_users: false,
      session_limit_policy: 'evict_oldest',
    }
  );
}

export async function updateMyProfile(payload: {
  display_name?: string;
  avatar_url?: string;
}): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/users/me/profile', {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export async function changeMyPassword(
  oldPassword: string,
  newPassword: string,
): Promise<{ ok: boolean; revoked_other_sessions?: number }> {
  return transport.request('/api/v1/users/me/password', {
    method: 'POST',
    body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
  });
}

export type ConnectionGrant = {
  id: string; name: string; scope: string; created_at: string; last_used_at: string;
};

export async function listConnections() {
  return (await transport.request<{ items: ConnectionGrant[] }>('/api/v1/auth/tokens')).items;
}

export function disconnectGrant(id: string) {
  return transport.request('/api/v1/auth/tokens/' + encodeURIComponent(id), { method: 'DELETE' });
}

export async function createScopedToken(
  name: string,
  scope: 'userscript' | 'mcp:read' | 'mcp:curate' | 'mcp:admin',
): Promise<{ ok: boolean; token: string; name: string; scope: string }> {
  return transport.request('/api/v1/auth/tokens', {
    method: 'POST',
    body: JSON.stringify({ name, scope }),
  });
}

// --- 10. Dual-Pool LLM Budget, Multi-Profiles & Translation Backfill ---
export interface V1LlmProfileItem {
  id: string;
  name: string;
  base_url: string;
  model: string;
  has_api_key?: boolean;
  api_key_masked?: string;
  supports_vision?: boolean;
  temperature?: number;
  disable_thinking?: boolean;
  price_in_per_m?: number;
  price_out_per_m?: number;
}

export interface V1LlmConfigState {
  profiles?: V1LlmProfileItem[];
  default_profile_id?: string;
  task_routes?: Record<string, string>;
  task_slots?: Array<{ key: string; label: string; hint?: string }>;
  base_url?: string;
  api_key_masked?: string;
  has_api_key?: boolean;
  model?: string;
  temperature?: number;
  disable_thinking?: boolean;
  daily_light_token_limit?: number;
  daily_backfill_token_limit?: number;
  daily_backfill_item_limit?: number;
  price_in_per_m?: number;
  price_out_per_m?: number;
  window_start_hour?: number;
  window_end_hour?: number;
  window_weekday_all?: boolean;
  paused?: boolean;
}

export interface V1LlmPresetRaw {
  id?: string;
  name?: string;
  base_url?: string;
  models?: string[];
  default_model?: string;
  price_in_per_m?: number;
  price_out_per_m?: number;
  disable_thinking?: boolean;
}

export interface V1LlmConfigResponse {
  config: V1LlmConfigState;
  presets: V1LlmPresetRaw[];
}

export async function fetchV1LlmConfig(): Promise<V1LlmConfigResponse> {
  const raw = await transport.request<Record<string, unknown>>('/api/v1/llm/config');
  const nested = raw?.config && typeof raw.config === 'object' ? (raw.config as V1LlmConfigState) : (raw as V1LlmConfigState);
  const presets = Array.isArray(raw?.presets) ? (raw.presets as V1LlmPresetRaw[]) : [];
  return { config: nested || {}, presets };
}

export type V1LlmConfigPatch = Omit<V1LlmConfigState, 'api_key_masked' | 'has_api_key' | 'paused' | 'task_slots'> & {
  api_key?: string;
};

export async function saveV1LlmConfig(payload: V1LlmConfigPatch): Promise<{ ok: boolean; config: V1LlmConfigState }> {
  return transport.request('/api/v1/llm/config', { method: 'PUT', body: JSON.stringify(payload) });
}

export async function testV1LlmConfig(payload: { base_url?: string; api_key?: string; model?: string }): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/llm/test', { method: 'POST', body: JSON.stringify(payload), timeoutMs: 20000 });
}

export async function testV1LlmProfile(payload: { profile_id?: string; draft?: Record<string, unknown> }) {
  return transport.request<{
    ok: boolean;
    latency_ms: number;
    error?: string;
    available_models?: string[];
  }>('/api/v1/ai/llm/test-profile', {
    method: 'POST', body: JSON.stringify(payload), timeoutMs: 20000,
  });
}

interface V1LlmUsageCounts {
  calls?: number;
  tok_total?: number;
  tok_in?: number;
  tok_out?: number;
  cost_usd?: number;
  tokens?: number;
  cost?: number;
}

type V1LlmUsagePool = V1LlmUsageCounts & {
  items_count?: number;
  item_limit?: number;
  token_limit?: number;
};

export interface V1LlmUsage {
  paused: boolean;
  circuit_tripped: boolean;
  trip_reason?: string;
  in_time_window?: boolean;
  today_light_pool: V1LlmUsagePool;
  today_backfill_pool: V1LlmUsagePool;
  by_task_type?: Array<V1LlmUsageCounts & { task_type: string }>;
}

export async function fetchV1LlmUsage(): Promise<V1LlmUsage> {
  return transport.request('/api/v1/llm/usage');
}

export async function toggleV1LlmPause(paused: boolean): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/llm/pause?paused=${paused ? 'true' : 'false'}`, { method: 'POST', body: '{}' });
}

export async function resetV1LlmBreaker(): Promise<{ ok: boolean; circuit_tripped: boolean }> {
  return transport.request('/api/v1/llm/reset-breaker', { method: 'POST', body: '{}' });
}

export async function resumeV1IdleBackfill(): Promise<{
  ok: boolean;
  paused?: boolean;
  circuit_tripped?: boolean;
  triggered?: boolean;
  busy?: boolean;
}> {
  return transport.request('/api/v1/llm/resume-idle', { method: 'POST', body: '{}' });
}

export async function fetchDailyDecksV1(
  mode: 'all' | 'plot' | 'visual' | 'explore' = 'all',
  batch = 0,
  limit = 12,
): Promise<{
  ok: boolean;
  mode: 'all' | 'plot' | 'visual' | 'explore';
  batch: number;
  decks: import('@/types/amane').DailyDeck[];
  recommend: import('@/types/amane').MediaItem[];
}> {
  const sp = new URLSearchParams();
  if (mode && mode !== 'all') sp.set('mode', mode);
  if (batch > 0) sp.set('batch', String(batch));
  if (limit !== 12) sp.set('limit', String(limit));
  const qs = sp.toString();
  return transport.request(`/api/v1/daily/decks${qs ? `?${qs}` : ''}`);
}

export async function saveDailyDeckV1(payload: {
  title: string;
  subtitle?: string;
  save_mode?: 'auto' | 'dynamic' | 'snapshot';
  save_rules?: Record<string, unknown>;
  item_ids?: number[];
}): Promise<{
  ok: boolean;
  kind: 'dynamic' | 'snapshot';
  id: number;
  name: string;
  count?: number;
  auto_updating?: boolean;
  message?: string;
}> {
  return transport.request('/api/v1/daily/decks/save', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function dismissDailyItemV1(payload: {
  canonical_key?: string;
  item_id?: number;
}): Promise<{ ok: boolean }> {
  return transport.request('/api/v1/daily/dismiss', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchLlmProfiles(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>>; profiles?: Array<Record<string, unknown>> }>('/api/v1/llm/profiles');
  return res.items || res.profiles || [];
}

export async function upsertLlmProfile(payload: Record<string, unknown>): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/llm/profiles', { method: 'POST', body: JSON.stringify(payload) });
}

export async function activateLlmProfile(name: string): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/llm/profiles/${encodeURIComponent(name)}/activate`, {
    method: 'POST',
    body: '{}',
  });
}

export async function deleteLlmProfile(name: string): Promise<void> {
  await transport.request(`/api/v1/llm/profiles/${encodeURIComponent(name)}`, { method: 'DELETE' });
}

export function translateItemV1(itemId: number): Promise<{
  ok: boolean;
  title?: string;
  plot?: string;
  translated_fields?: string[];
  providers?: string[];
  detail?: string;
}> {
  return transport.request(`/api/v1/items/${itemId}/translate`, { method: 'POST', body: '{}', timeoutMs: 120000 });
}

export interface TranslatePolicy {
  warm_mode: 'on_demand' | 'new_only' | 'backfill';
  offpeak_only: boolean;
}

export interface TranslatePlanSummary {
  ok?: boolean;
  candidates?: Array<Record<string, unknown>>;
  total: number;
  eligible_total: number;
  done_total: number;
  pending_total: number;
  pending_title: number;
  pending_plot: number;
  cache_entries: number;
  batch_count: number;
  est_tokens: number;
  est_cny: number;
  policy: TranslatePolicy;
}

export async function fetchTranslatePlan(limit = 30): Promise<TranslatePlanSummary> {
  return transport.request(`/api/v1/translate/plan?limit=${encodeURIComponent(String(limit))}`);
}

export async function saveTranslatePolicy(patch: Partial<TranslatePolicy>): Promise<{ ok: boolean } & TranslatePolicy> {
  return transport.request('/api/v1/translate/policy', {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
}

export interface TranslateBackfillStatus {
  ok?: boolean;
  running: boolean;
  already_running?: boolean;
  total: number;
  done: number;
  translated: number;
  cache_hits: number;
  failed: number;
  current_number?: string;
  stopped_reason?: string;
  recent_log?: string[];
  policy?: TranslatePolicy;
}

export async function runTranslateBackfill(limit = 20, ignoreWindow = true): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/translate/backfill', {
    method: 'POST',
    body: JSON.stringify({ limit, ignore_window: ignoreWindow }),
    timeoutMs: 120000,
  });
}

export async function startTranslateBackfillBg(limit = 30, ignoreWindow = true): Promise<TranslateBackfillStatus> {
  return transport.request('/api/v1/translate/backfill/start', {
    method: 'POST',
    body: JSON.stringify({ limit, ignore_window: ignoreWindow }),
  });
}

export async function stopTranslateBackfillBg(): Promise<TranslateBackfillStatus> {
  return transport.request('/api/v1/translate/backfill/stop', {
    method: 'POST',
    body: '{}',
  });
}

export async function fetchTranslateBackfillStatus(): Promise<TranslateBackfillStatus> {
  return transport.request('/api/v1/translate/backfill/status');
}

// --- 11. Hot Backup, Portable Export/Import & Rollback ---
export async function fetchBackupList(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/backup/list');
  return Array.isArray(res.items) ? res.items : [];
}

export async function triggerHotBackup(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/backup/hot', { method: 'POST', body: '{}' });
}

export async function exportV1Backup(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/backup/export');
}

export async function importV1Backup(payload: Record<string, unknown>): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/backup/import', {
    method: 'POST',
    body: JSON.stringify(payload),
    timeoutMs: 60000,
  });
}

export async function fetchBackupRollbackInfo(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/backup/rollback-info');
}

export async function executeBackupRollback(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/backup/rollback', { method: 'POST', body: '{}' });
}

// --- 12. Dynamic Smart Collections & Moment Playlists ---
export async function fetchSmartCollections(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/collections/smart');
  return Array.isArray(res.items) ? res.items : [];
}

export async function createSmartCollection(name: string, description: string, rules: Record<string, unknown>): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/collections/smart', {
    method: 'POST',
    body: JSON.stringify({ name, description, rules }),
  });
}

export async function fetchSmartCollectionItems(collectionId: number): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>(`/api/v1/collections/smart/${collectionId}/items`);
  return Array.isArray(res.items) ? res.items : [];
}

export function previewSmartCollection(rules: Record<string, unknown>) {
  return transport.request<{ total: number; items: { number: string; title: string }[] }>('/api/v1/collections/smart/preview', {
    method: 'POST', body: JSON.stringify({ name: '预览', rules }),
  });
}

export async function updateSmartCollection(
  collectionId: number,
  patch: { name?: string; rules?: Record<string, unknown> },
): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/collections/smart/${collectionId}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
}

export async function deleteSmartCollection(collectionId: number): Promise<void> {
  await transport.request(`/api/v1/collections/smart/${collectionId}`, { method: 'DELETE' });
}

export async function fetchMomentPlaylists(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/collections/moments');
  return Array.isArray(res.items) ? res.items : [];
}

export async function createMomentPlaylist(name: string, description = ''): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/collections/moments', {
    method: 'POST',
    body: JSON.stringify({ name, description }),
  });
}

export async function updateMomentPlaylist(
  playlistId: number,
  patch: { name?: string; description?: string },
): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/collections/moments/${playlistId}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
}

export async function deleteMomentPlaylist(playlistId: number): Promise<void> {
  await transport.request(`/api/v1/collections/moments/${playlistId}`, { method: 'DELETE' });
}

export async function addMomentPlaylistItem(
  playlistId: number,
  payload: { canonical_key: string; start_ms: number; end_ms: number; label: string; quote_text?: string },
): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/collections/moments/${playlistId}/items`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function deleteMomentPlaylistItem(playlistId: number, entryId: number): Promise<void> {
  await transport.request(`/api/v1/collections/moments/${playlistId}/items/${entryId}`, { method: 'DELETE' });
}

export async function hideFacetTagV1(tagName: string): Promise<void> {
  await transport.request(`/api/user/facets/tag/${encodeURIComponent(tagName)}/hide`, {
    method: 'POST',
    body: JSON.stringify({ hidden: true }),
  });
}

export async function fetchTierSnapshotDetailV1(sid: number): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/tier/snapshots/${sid}`);
}

// --- 13. Full 14-Report Stats, Annual Report, Satisfaction Check-ins, Cast Tokens, Virtual Facets, Update Manifest ---
export async function fetchStatsReport(
  endpoint:
    | 'overview'
    | 'trend'
    | 'when'
    | 'heat'
    | 'calendar'
    | 'annual'
    | 'top'
    | 'tag-hygiene'
    | 'dropoff'
    | 'dropcurve'
    | 'idle'
    | 'funnel'
    | 'conflict'
    | 'satisfaction',
  query = '',
): Promise<Record<string, unknown>> {
  const qs = query ? `?${query}` : '';
  return transport.request(`/api/v1/stats/${endpoint}${qs}`);
}

export interface SatisfactionEvent {
  id: number;
  marked_date: string;
  local_hour: number;
  position_sec: number;
  duration_sec: number;
  source_id: number;
  note: string;
  created_at: string;
}

export interface SatisfactionSummary {
  ok?: boolean;
  id?: number;
  removed_id?: number;
  canonical_key: string;
  count: number;
  last_at: string;
  events: SatisfactionEvent[];
}

export async function fetchSatisfactionV1(canonicalKey: string): Promise<SatisfactionSummary> {
  return transport.request(`/api/v1/satisfaction/${encodeURIComponent(canonicalKey)}`);
}

export async function recordSatisfactionV1(
  canonicalKey: string,
  payload: {
    position_sec?: number;
    duration_sec?: number;
    source_id?: number;
    local_hour?: number;
    marked_date?: string;
    note?: string;
  } = {},
): Promise<SatisfactionSummary> {
  return transport.request(`/api/v1/satisfaction/${encodeURIComponent(canonicalKey)}`, {
    method: 'POST',
    body: JSON.stringify({
      local_hour: new Date().getHours(),
      ...payload,
    }),
  });
}

export async function undoLatestSatisfactionV1(canonicalKey: string): Promise<SatisfactionSummary> {
  return transport.request(`/api/v1/satisfaction/${encodeURIComponent(canonicalKey)}/latest`, {
    method: 'DELETE',
  });
}

export async function clearSatisfactionV1(canonicalKey = ''): Promise<{ ok: boolean; deleted: number }> {
  const path = canonicalKey
    ? `/api/v1/satisfaction/${encodeURIComponent(canonicalKey)}`
    : '/api/v1/satisfaction';
  return transport.request(path, { method: 'DELETE' });
}

export async function fetchCastTokens(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{
    items?: Array<Record<string, unknown>>;
    data?: { items?: Array<Record<string, unknown>> };
  }>('/api/v1/cast/tokens');
  const list = res.data?.items ?? res.items;
  return Array.isArray(list) ? list : [];
}

export async function createCastToken(hours = 12): Promise<{
  token: string;
  created_at?: string;
  expires_at?: string;
  ttl_hours?: number;
  base?: string;
}> {
  const res = await transport.request<{
    ok?: boolean;
    data?: { token: string; created_at?: string; expires_at?: string; ttl_hours?: number; base?: string };
    token?: string;
  }>('/api/v1/cast/tokens', {
    method: 'POST',
    body: JSON.stringify({ hours }),
  });
  return res.data || { token: res.token || '' };
}

export async function revokeCastToken(token: string): Promise<void> {
  await transport.request(`/api/v1/cast/tokens/${encodeURIComponent(token)}`, { method: 'DELETE' });
}

export async function fetchUpdateManifest(): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/update/manifest');
}

export async function fetchVirtualFacets(): Promise<Array<Record<string, unknown>>> {
  type Facets = Array<Record<string, unknown>>;
  const res = await transport.request<{ data?: Facets | { items?: Facets } }>('/api/v1/virtual-facets');
  const items = Array.isArray(res.data) ? res.data : res.data?.items;
  if (!Array.isArray(items)) throw new Error('分类列表暂时无法读取');
  return items;
}

export async function createVirtualFacet(kind: string, name: string): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/virtual-facets/create', {
    method: 'POST',
    body: JSON.stringify({ kind, name }),
  });
}

export async function deleteVirtualFacet(kind: string, name: string): Promise<void> {
  await transport.request('/api/v1/virtual-facets/delete', {
    method: 'POST',
    body: JSON.stringify({ kind, name }),
  });
}

export async function fetchMyComments(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/comments/mine');
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchAllAnnotations(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/annotations');
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchLikedStills(): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>('/api/v1/stills/liked');
  return Array.isArray(res.items) ? res.items : [];
}

export async function fetchTopFacetSuggestionsPage(
  kind = 'tag',
  q = '',
  limit = 60,
  offset = 0,
): Promise<{ items: Array<{ id?: number; name: string; count: number }>; total: number; has_more: boolean }> {
  const sp = new URLSearchParams({ kind, limit: String(limit), offset: String(offset) });
  if (q.trim()) sp.set('q', q.trim());
  const res = await transport.request<{
    items?: Array<{ id?: number; name: string; count: number }>;
    total?: number;
    has_more?: boolean;
  }>(`/api/v1/facets/top?${sp.toString()}`);
  const items = Array.isArray(res.items) ? res.items : [];
  const total = typeof res.total === 'number' ? res.total : offset + items.length;
  return { items, total, has_more: typeof res.has_more === 'boolean' ? res.has_more : offset + items.length < total };
}

export async function fetchTopFacetSuggestions(kind = 'tag', q = '', limit = 20): Promise<Array<{ id?: number; name: string; count: number }>> {
  const page = await fetchTopFacetSuggestionsPage(kind, q, limit, 0);
  return page.items;
}

export async function fetchSeriesByTags(tags: string[]): Promise<Array<Record<string, unknown>>> {
  const sp = new URLSearchParams({ tags: tags.join(',') });
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>(`/api/v1/facets/series/by-tags?${sp.toString()}`);
  return Array.isArray(res.items) ? res.items : [];
}

export async function uploadCustomCover(canonicalKey: string, dataUrl: string, selectedFrame = false): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/cover/${encodeURIComponent(canonicalKey)}`, {
    method: 'POST',
    body: JSON.stringify({ data: dataUrl, ...(selectedFrame ? { selected_frame: true } : {}) }),
  });
}

export async function clearCustomCover(canonicalKey: string): Promise<void> {
  await transport.request(`/api/v1/cover/${encodeURIComponent(canonicalKey)}`, { method: 'DELETE' });
}

export interface CatalogSourceV1 {
  observation_key?: string;
  id?: number;
  file_path?: string;
  desktop_smb_path?: string;
  play_direct?: string;
  play_remux?: string;
  play_transcode?: string;
  version_tags?: string[];
  is_online?: number | boolean;
  duration_sec?: number;
  is_strm?: boolean | number;
  is_cloud_mount?: boolean | number;
  resolution?: string;
  file_size?: number;
  source_title?: string;
  part_number?: number;
  part_group?: number;
  part_count?: number;
  [key: string]: unknown;
}

export async function fetchItemCatalogDetailV1(
  canonicalKey: string,
): Promise<Record<string, unknown> & { sources?: CatalogSourceV1[] }> {
  return transport.request(`/api/v1/catalog/items/${encodeURIComponent(canonicalKey)}`);
}

export async function fetchItemFacetsV1(canonicalKey: string): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/catalog/items/${encodeURIComponent(canonicalKey)}/facets`);
}

export async function fetchItemSiblingsV1(canonicalKey: string): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>(`/api/v1/catalog/items/${encodeURIComponent(canonicalKey)}/siblings`);
  return Array.isArray(res.items) ? res.items : [];
}

// --- 14. LAN Discovery Admin Hot-Config (`GET/PUT /api/v1/network/discovery`) ---
export interface HomeNetwork {
  local: boolean;
  enabled: boolean;
  active: boolean;
  discovery: boolean;
  address: string;
  issue: string;
  selected: string;
  networks: Array<{ key: string; name: string; ip: string }>;
}

export function setHomeNetwork(network: string): Promise<HomeNetwork> {
  return transport.request<HomeNetwork>('/api/v1/network/home', {
    method: 'PUT', headers: { 'X-AVera-Home': '1' }, body: JSON.stringify({ network }),
  });
}

export interface LanDiscoveryAdminStatus {
  home?: HomeNetwork;
  enabled: boolean;
  server_id: string;
  server_name: string;
  advertise_url: string;
  wan_url: string;
  share_wan_url: boolean;
  udp_port?: number;
  mdns_active?: boolean;
  udp_active?: boolean;
  local_ipv4s?: string[];
}

function normalizeLanDiscoveryStatus(raw: Record<string, unknown>): LanDiscoveryAdminStatus {
  const cfg = (raw.config && typeof raw.config === 'object' ? raw.config : raw) as Record<string, unknown>;
  const rt = (raw.runtime && typeof raw.runtime === 'object' ? raw.runtime : {}) as Record<string, unknown>;
  return {
    home: raw.home as HomeNetwork | undefined,
    enabled: cfg.enabled !== false,
    server_id: String(cfg.server_id || ''),
    server_name: String(cfg.server_name || 'AVera Server'),
    advertise_url: String(cfg.advertise_url || ''),
    wan_url: String(cfg.wan_url || ''),
    share_wan_url: Boolean(cfg.share_wan_url),
    udp_port: Number(rt.udp_bound_port ?? cfg.udp_port ?? 8781),
    mdns_active: Boolean(rt.mdns_running ?? cfg.mdns_active),
    udp_active: Boolean(rt.udp_running ?? cfg.udp_active),
    local_ipv4s: Array.isArray(rt.local_ips) ? (rt.local_ips as string[]) : Array.isArray(cfg.local_ipv4s) ? (cfg.local_ipv4s as string[]) : [],
  };
}

export async function fetchLanDiscoveryConfig(): Promise<LanDiscoveryAdminStatus> {
  const raw = await transport.request<Record<string, unknown>>('/api/v1/network/discovery');
  return normalizeLanDiscoveryStatus(raw);
}

export async function updateLanDiscoveryConfig(patch: Partial<LanDiscoveryAdminStatus>): Promise<LanDiscoveryAdminStatus> {
  const raw = await transport.request<Record<string, unknown>>('/api/v1/network/discovery', {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
  return normalizeLanDiscoveryStatus(raw);
}

// --- 15. Auto-Ingest 4-Stage Flywheel (`GET/PUT /api/v1/ingest/pipeline/*`) ---
export interface IngestPipelineConfig {
  stage1_scrape: 'immediate' | 'night_only' | 'off' | string;
  stage2_warmup: 'immediate' | 'night_only' | 'off' | string;
  stage3_subtitle: 'immediate' | 'night_only' | 'off' | string;
  stage4_ai: 'immediate' | 'night_only' | 'off' | string;
  night_start_hour?: number;
  night_end_hour?: number;
  auto_scan_enabled?: boolean;
  auto_scan_interval_sec?: number;
  subtitle_min_score?: number;
}

export async function fetchIngestPipelineConfig(): Promise<IngestPipelineConfig> {
  const res = await transport.request<{ ok?: boolean; config?: IngestPipelineConfig }>('/api/v1/ingest/pipeline/config');
  return res.config || {
    stage1_scrape: 'immediate',
    stage2_warmup: 'night_only',
    stage3_subtitle: 'night_only',
    stage4_ai: 'off',
  };
}

export async function updateIngestPipelineConfig(patch: Partial<IngestPipelineConfig>): Promise<IngestPipelineConfig> {
  const res = await transport.request<{ ok?: boolean; config?: IngestPipelineConfig }>('/api/v1/ingest/pipeline/config', {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
  return res.config || (patch as IngestPipelineConfig);
}

export async function fetchIngestPipelineStatus(limit = 40, state = ''): Promise<Record<string, unknown>> {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (state) qs.set('state', state);
  return transport.request(`/api/v1/ingest/pipeline/status?${qs.toString()}`);
}

export async function retryIngestPipelineJobs(payload: {
  canonical_keys?: string[];
  state?: string;
  error_group?: string;
  reset_stage?: boolean;
}): Promise<{ ok: boolean; retried: number; canonical_keys: string[] }> {
  return transport.request('/api/v1/ingest/pipeline/retry', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

// --- 16. Pool Channels (`auto_push` / `manual_review`) & Batch Decide ---
export interface PoolChannelConfig {
  read_only?: boolean;
  channel: string;
  name?: string;
  is_builtin?: boolean;
  enabled: boolean;
  dispatch_mode: 'manual_review' | 'auto_push' | string;
  poll_interval_minutes?: number;
  auto_push_filters?: {
    blocked_keywords?: string[];
    skip_compilations?: boolean;
    max_per_run?: number;
    require_links?: boolean;
  };
  counts?: Record<string, number>;
  pending_count?: number;
  wanted_count?: number;
  updated_at?: string;
}

export async function fetchPoolChannels(): Promise<PoolChannelConfig[]> {
  const res = await transport.request<{ items?: PoolChannelConfig[]; channels?: PoolChannelConfig[] }>('/api/v1/pool/channels');
  const list = res.items ?? res.channels;
  return Array.isArray(list) ? list : [];
}

export async function createOrUpdatePoolChannel(
  payload: Partial<PoolChannelConfig> & { channel: string },
): Promise<{ ok: boolean; channel: PoolChannelConfig }> {
  return transport.request('/api/v1/pool/channels', {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export async function updatePoolChannel(channel: string, patch: Partial<PoolChannelConfig>): Promise<Record<string, unknown>> {
  return transport.request(`/api/v1/pool/channels/${encodeURIComponent(channel)}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  });
}

export type ReceivingTool = Pick<PluginAction, 'plugin_id' | 'id' | 'label'> & { single_link?: boolean };

export async function listReceivingTools() {
  return (await transport.request<{ items: ReceivingTool[] }>('/api/v1/pool/tools')).items;
}

export function retryPoolDelivery(itemId: number) {
  return transport.request<{state: string; message: string}>('/api/v1/pool/items/' + itemId + '/retry-delivery', {
    method: 'POST', body: '{}',
  });
}

export async function batchDecidePoolItems(payload: {
  item_ids: number[];
  decision: 'want' | 'tombstone' | 'defer';
  reason?: string;
  trigger_action?: string;
  selected_uri?: string;
}): Promise<Record<string, unknown>> {
  return transport.request('/api/v1/pool/items/batch-decide', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

// --- 17. Full Tier List v1 (Current + Generate + Snapshots + Pick + Delete) ---
export interface TierSlotV1 {
  score: number;
  title: string;
  items: Array<{
    id: number;
    kind: string;
    name: string;
    number?: string;
    image?: string;
    score?: number;
  }>;
  more?: number;
}

export interface TierSnapshotV1 {
  id: number;
  created_at: string;
  title: string;
  summary: string;
  total: number;
  thumbs: string[];
  picked: boolean;
  tiers?: TierSlotV1[];
}

export async function fetchTierCurrentV1(): Promise<{ ok: boolean; reason?: string; data?: TierSnapshotV1 }> {
  return transport.request('/api/v1/tier/current');
}

export async function generateTierV1(filters: {
  kinds?: string[];
  favorite_only?: boolean;
  include_unrated?: boolean;
  rated_days?: number;
  limit_per_tier?: number;
  title?: string;
}): Promise<{ ok: boolean; data?: TierSnapshotV1 }> {
  return transport.request('/api/v1/tier/generate', {
    method: 'POST',
    body: JSON.stringify(filters),
  });
}

export async function fetchTierSnapshotsV1(limit = 20): Promise<TierSnapshotV1[]> {
  const res = await transport.request<{ data?: { items?: TierSnapshotV1[] }; items?: TierSnapshotV1[] }>(
    `/api/v1/tier/snapshots?limit=${limit}`,
  );
  const list = res.data?.items ?? res.items;
  return Array.isArray(list) ? list : [];
}

export async function pickTierSnapshotV1(id: number): Promise<void> {
  await transport.request('/api/v1/tier/pick', {
    method: 'POST',
    body: JSON.stringify({ id }),
  });
}

export async function deleteTierSnapshotV1(id: number): Promise<void> {
  await transport.request(`/api/v1/tier/snapshots/${id}`, { method: 'DELETE' });
}

// --- 18. Actor Stills & AI Analyzed Films ---
export async function fetchActorStillsV1(actorId: number, limit = 24): Promise<Array<Record<string, unknown>>> {
  const res = await transport.request<{ items?: Array<Record<string, unknown>> }>(
    `/api/v1/actors/${actorId}/stills?limit=${limit}`,
  );
  return Array.isArray(res.items) ? res.items : [];
}

export interface AnalyzedFilmsRespV1 {
  items: Array<Record<string, unknown>>;
  total: number;
  type_counts?: Record<string, number>;
  story_total?: number;
  unwritten_total?: number;
  mood_counts?: {
    dialogue: number;
    long: number;
    recent: number;
    favorite: number;
  };
}

export async function fetchAnalyzedFilmsV1(params: {
  limit?: number;
  offset?: number;
  q?: string;
  story_only?: boolean;
  exclude_story?: boolean;
  content_type?: string;
  sort?: 'recent' | 'chapters' | 'random' | 'dialogue';
  mood?: '' | 'dialogue' | 'long' | 'recent' | 'favorite';
  seed?: number;
  include_counts?: boolean;
} = {}): Promise<AnalyzedFilmsRespV1> {
  const sp = new URLSearchParams();
  sp.set('limit', String(params.limit ?? 40));
  sp.set('offset', String(params.offset ?? 0));
  if (params.q?.trim()) sp.set('q', params.q.trim());
  if (params.story_only) sp.set('story_only', '1');
  if (params.exclude_story) sp.set('exclude_story', '1');
  if (params.content_type) sp.set('content_type', params.content_type);
  if (params.sort && params.sort !== 'recent') sp.set('sort', params.sort);
  if (params.mood) sp.set('mood', params.mood);
  if (params.seed && params.seed > 0) sp.set('seed', String(params.seed));
  if (params.include_counts) sp.set('include_counts', '1');
  const res = await transport.request<Partial<AnalyzedFilmsRespV1>>(
    `/api/v1/ai/analyzed?${sp.toString()}`,
  );
  return {
    type_counts: res.type_counts,
    items: Array.isArray(res.items) ? res.items : [],
    total: Number(res.total ?? (res.items?.length || 0)),
    story_total: typeof res.story_total === 'number' ? res.story_total : undefined,
    unwritten_total: typeof res.unwritten_total === 'number' ? res.unwritten_total : undefined,
    mood_counts: res.mood_counts,
  };
}

export interface FilterVisualFacetItemV1 {
  id: string;
  name: string;
  count: number;
}

export interface FilterPlotTagFacetItemV1 {
  name: string;
  count: number;
}

export interface FilterFacetsV1 {
  ok: boolean;
  visual: {
    outfit: FilterVisualFacetItemV1[];
    look: FilterVisualFacetItemV1[];
    state: FilterVisualFacetItemV1[];
    scene: FilterVisualFacetItemV1[];
  };
  plot_tags: FilterPlotTagFacetItemV1[];
  counts: {
    has_story: number;
    has_chapters: number;
    has_visual: number;
    no_local: number;
    local: number;
    satisfied: number;
    has_picks: number;
  };
}

export type FilterFacetSectionV1 = 'visual' | 'plot' | 'counts';

export interface FilterFacetsVisualV1 {
  ok: boolean;
  visual: {
    outfit: FilterVisualFacetItemV1[];
    look: FilterVisualFacetItemV1[];
    state: FilterVisualFacetItemV1[];
    scene: FilterVisualFacetItemV1[];
  };
  counts?: {
    has_visual?: number;
  };
}

export interface FilterFacetsPlotV1 {
  ok: boolean;
  plot_tags: FilterPlotTagFacetItemV1[];
}

export interface FilterFacetsCountsV1 {
  ok: boolean;
  counts: {
    has_story?: number;
    has_chapters?: number;
    no_local?: number;
    local?: number;
    satisfied?: number;
    has_picks?: number;
  };
}

function optFiniteNumber(val: unknown): number | undefined {
  if (typeof val === 'number' && Number.isFinite(val)) return val;
  if (typeof val === 'string' && val.trim() !== '') {
    const parsed = Number(val);
    if (Number.isFinite(parsed)) return parsed;
  }
  return undefined;
}

export async function fetchFilterFacetsV1(): Promise<FilterFacetsV1>;
export async function fetchFilterFacetsV1(
  section: 'visual',
  options?: { signal?: AbortSignal },
): Promise<FilterFacetsVisualV1>;
export async function fetchFilterFacetsV1(
  section: 'plot',
  options?: { signal?: AbortSignal },
): Promise<FilterFacetsPlotV1>;
export async function fetchFilterFacetsV1(
  section: 'counts',
  options?: { signal?: AbortSignal },
): Promise<FilterFacetsCountsV1>;
export async function fetchFilterFacetsV1(
  section?: FilterFacetSectionV1,
  options?: { signal?: AbortSignal },
): Promise<FilterFacetsV1 | FilterFacetsVisualV1 | FilterFacetsPlotV1 | FilterFacetsCountsV1> {
  const reqOpts = options?.signal ? { signal: options.signal } : undefined;
  if (section === 'visual') {
    const res = await transport.request<Partial<FilterFacetsV1>>('/api/v1/filter/facets?section=visual', reqOpts);
    const hasVisual = optFiniteNumber(res.counts?.has_visual);
    return {
      ok: Boolean(res.ok ?? true),
      visual: {
        outfit: Array.isArray(res.visual?.outfit) ? res.visual.outfit : [],
        look: Array.isArray(res.visual?.look) ? res.visual.look : [],
        state: Array.isArray(res.visual?.state) ? res.visual.state : [],
        scene: Array.isArray(res.visual?.scene) ? res.visual.scene : [],
      },
      ...(hasVisual !== undefined ? { counts: { has_visual: hasVisual } } : {}),
    };
  }
  if (section === 'plot') {
    const res = await transport.request<Partial<FilterFacetsV1>>('/api/v1/filter/facets?section=plot', reqOpts);
    return {
      ok: Boolean(res.ok ?? true),
      plot_tags: Array.isArray(res.plot_tags) ? res.plot_tags : [],
    };
  }
  if (section === 'counts') {
    const res = await transport.request<Partial<FilterFacetsV1>>('/api/v1/filter/facets?section=counts', reqOpts);
    const rawCounts = res.counts as Record<string, unknown> | undefined;
    const counts: FilterFacetsCountsV1['counts'] = {};
    if (rawCounts) {
      const hasStory = optFiniteNumber(rawCounts.has_story);
      if (hasStory !== undefined) counts.has_story = hasStory;
      const hasChapters = optFiniteNumber(rawCounts.has_chapters);
      if (hasChapters !== undefined) counts.has_chapters = hasChapters;
      const noLocal = optFiniteNumber(rawCounts.no_local);
      if (noLocal !== undefined) counts.no_local = noLocal;
      const local = optFiniteNumber(rawCounts.local);
      if (local !== undefined) counts.local = local;
      const satisfied = optFiniteNumber(rawCounts.satisfied);
      if (satisfied !== undefined) counts.satisfied = satisfied;
      const hasPicks = optFiniteNumber(rawCounts.has_picks);
      if (hasPicks !== undefined) counts.has_picks = hasPicks;
    }
    return {
      ok: Boolean(res.ok ?? true),
      counts,
    };
  }
  const res = await transport.request<Partial<FilterFacetsV1>>('/api/v1/filter/facets', reqOpts);
  return {
    ok: Boolean(res.ok ?? true),
    visual: {
      outfit: Array.isArray(res.visual?.outfit) ? res.visual.outfit : [],
      look: Array.isArray(res.visual?.look) ? res.visual.look : [],
      state: Array.isArray(res.visual?.state) ? res.visual.state : [],
      scene: Array.isArray(res.visual?.scene) ? res.visual.scene : [],
    },
    plot_tags: Array.isArray(res.plot_tags) ? res.plot_tags : [],
    counts: {
      has_story: Number(res.counts?.has_story ?? 0),
      has_chapters: Number(res.counts?.has_chapters ?? 0),
      has_visual: Number(res.counts?.has_visual ?? 0),
      no_local: Number(res.counts?.no_local ?? 0),
      local: Number(res.counts?.local ?? 0),
      satisfied: Number(res.counts?.satisfied ?? 0),
      has_picks: Number(res.counts?.has_picks ?? 0),
    },
  };
}
