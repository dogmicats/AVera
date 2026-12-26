import { httpDelete, httpGet, httpPatch, httpPost, httpPut } from './Http';
import { Store } from './Store';
import { AppConfig } from './AppConfig';
import { StreamList } from './Types';

/**
 * AVera 强类型 `/api/v1/*` 统一网络客户端。
 *
 * - 全部请求经 `Authorization: Bearer <token>` 认证，严禁任何 URL `?token=`；
 * - 覆盖能力发现、扫码短码授权、云端用户偏好、自治管家战报与任务、分来源订阅池与墓碑台账、刮削异常分诊与前后缀自学习。
 */

export interface QrCreateResult {
  ok: boolean;
  code: string;
  state: string;
  qr_uri: string;
  expires_in: number;
  expires_at: string;
}

export interface QrPollResult {
  ok: boolean;
  state: string;
  user_id?: number;
  bearer_token?: string;
  csrf_token?: string;
  detail?: string;
}

export interface PublicUserItem {
  id: number;
  username: string;
  display_name: string;
  avatar_url: string;
}

export interface PublicUsersResult {
  items: PublicUserItem[];
  hidden_reason: string;
}

export interface UserMeInfo {
  user_id: number;
  username: string;
  display_name: string;
  avatar_url: string;
  role: string;
  is_disabled: boolean;
  hidden_on_login: boolean;
  allowed_library_ids: string[] | null;
  can_download: boolean;
  local_scope?: string;
  can_use_ai: boolean;
  ai_daily_budget_usd: number | null;
  can_cast: boolean;
  can_edit_meta: boolean;
  max_concurrent_sessions: number;
}

export interface AdminUserItem {
  id: number;
  username: string;
  display_name: string;
  avatar_url: string;
  role: string;
  is_disabled: boolean;
  hidden_on_login: boolean;
  allowed_library_ids: string[] | null;
  can_download: boolean;
  can_use_ai: boolean;
  ai_daily_budget_usd: number | null;
  can_cast: boolean;
  can_edit_meta: boolean;
  max_concurrent_sessions: number;
  active_sessions: number;
  created_at: string;
}

export interface SessionItem {
  session_ref: string;
  user_id: number;
  username: string;
  display_name: string;
  role: string;
  device_name: string;
  device_type: string;
  ip: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  revoked_at: string;
}

export interface AuthPolicySettings {
  hide_users_on_wan: boolean;
  hide_all_public_users: boolean;
  session_limit_policy: string;
}

export interface LanDiscoveryConfig {
  enabled: boolean;
  env_enabled: boolean;
  server_id: string;
  server_name: string;
  port: number;
  udp_port: number;
  mdns_enabled: boolean;
  advertise_url: string;
  wan_url: string;
  share_wan_url: boolean;
}

export interface LanDiscoveryRuntime {
  udp_running: boolean;
  udp_bound_port: number;
  udp_error: string;
  mdns_running: boolean;
  mdns_backend: string;
  mdns_error: string;
  local_ips: string[];
}

export interface LanDiscoveryAdminStatus {
  ok: boolean;
  config: LanDiscoveryConfig;
  runtime: LanDiscoveryRuntime;
}

interface DownloadTaskAction {
  action: string;
  revision: number;
}

export interface DownloadQueueEntry {
  task_id: string;
  title: string;
  canonical_key: string;
  state: string;
  reason: string;
  paused: boolean;
  migration_hold: boolean;
  priority: number;
  progress: number;
  revision: number;
  actions: string[];
}

export interface DownloadQueuePage {
  items: DownloadQueueEntry[];
  total: number;
  can_download: boolean;
  dispatch_enabled: boolean;
  counts: Record<string, number>;
}

export interface DownloadServiceOption {
  id: string;
  name: string;
}

export interface DownloadRouteMap {
  magnet: string;
  ed2k: string;
}

export interface DownloadChoices {
  routes: DownloadRouteMap;
  services: DownloadServiceOption[];
  dispatch_enabled: boolean;
}

interface DownloadSelectionBody {
  item_id: number;
  selected_uri: string;
  provider: string;
  use_route: boolean;
}

export interface DownloadSelectionTask {
  state: string;
  title: string;
}

export interface DownloadSelectionResult {
  created: boolean;
  task: DownloadSelectionTask;
}

export interface PoolAutoPushFilters {
  blocked_keywords: string[];
  skip_compilations: boolean;
  max_per_run: number;
  require_links: boolean;
}

export interface PoolChannelInfo {
  read_only?: boolean;
  channel: string;
  name: string;
  is_builtin: boolean;
  enabled: boolean;
  dispatch_mode: string; // 'manual_review' | 'auto_push'
  poll_interval_minutes: number;
  auto_push_filters: PoolAutoPushFilters;
  pending_count: number;
  wanted_count: number;
  updated_at: string;
}

export interface PoolChannelsResult {
  ok: boolean;
  channels: PoolChannelInfo[];
  total: number;
}

export interface PoolBatchDecideBody {
  item_ids: number[];
  decision: string;
  reason: string;
  trigger_action?: string;
  selected_uri?: string;
}

export interface PoolBatchDecideResult {
  ok: boolean;
  decision: string;
  updated_count: number;
  failed_ids: number[];
}

export interface LoginResult {
  ok: boolean;
  bearer_token: string;
  csrf_token: string;
  expires_at: string;
  evicted_sessions?: number;
  session_notice?: string;
}

export interface UserPreferencesData {
  card_title_fields: string[];
  card_title_separator: string;
  theme: string;
  home_modules: string[];
  daily_preset: string;
  explore_ratio: number;
  grid_columns: number;
  still_columns: number;
}

export interface UserPreferencesResult {
  ok: boolean;
  preferences: UserPreferencesData;
  updated_at: string;
}

export interface CaretakerJob {
  job_id: string;
  name: string;
  category: string;
  enabled: boolean;
  schedule_mode: string;
  sla_minutes: number;
  state: string;
  last_run_at: string;
  last_summary: string;
  last_error: string;
}

export interface CaretakerRun {
  id: number;
  job_id: string;
  status: string;
  summary: string;
  started_at: string;
  finished_at: string;
}

export interface CaretakerIncident {
  id: number;
  job_id: string;
  severity: string;
  status: string;
  reason_human: string;
  impact_scope: string;
  actionable_fixes: string[];
  created_at: string;
}

export interface CaretakerDigest {
  ok: boolean;
  headline: string;
  healthy_jobs: number;
  total_jobs: number;
  open_incidents_count: number;
  open_triage_count: number;
  jobs: CaretakerJob[];
  recent_runs: CaretakerRun[];
  open_incidents: CaretakerIncident[];
}

export interface PoolCompareInfo {
  current_label?: string;
  current_score?: number;
  incoming_label?: string;
  incoming_score?: number;
}

export interface PoolItemPayload {
  poster_url?: string;
  score?: number;
  version_tags?: string[];
  file_size?: number;
  links?: string[];
  title?: string;
  compare?: PoolCompareInfo;
}

export interface PoolTool {
  plugin_id: string;
  id: string;
  label: string;
  single_link: boolean;
}

export interface PoolTarget {
  min_resolution: number;
  subtitled: boolean;
  require_local: boolean;
}

interface PoolTargetBody {
  target: PoolTarget | null;
}

export interface PoolReceipt {
  state: string;
  message: string;
  can_retry: boolean;
}

export interface PoolLinkCandidate {
  uri: string;
  label: string;
  size_text: string;
}

export interface PoolItem {
  id: number;
  wait_target?: PoolTarget;
  target_met?: boolean;
  delivery?: PoolReceipt;
  links?: PoolLinkCandidate[];
  source_label?: string;
  canonical_key: string;
  source_channel: string;
  state: string;
  title: string;
  ingest_note: string;
  created_at: string;
  updated_at: string;
  payload: PoolItemPayload;
}

export interface PoolListResult {
  ok: boolean;
  items: PoolItem[];
  total: number;
  counts_by_state: Record<string, number>;
}

export interface PoolTombstone {
  canonical_key: string;
  reason: string;
  source_channel: string;
  created_at: string;
}

export interface TriageItem {
  id: number;
  file_path: string;
  library_key: string;
  guessed_number: string;
  status: string;
  reason_code: string;
  reason_human: string;
  impact_scope: string;
  suggested_fixes: string[];
  updated_at: string;
}

export interface TriageInboxResult {
  items: TriageItem[];
  total: number;
}

export interface AffixRule {
  id: number;
  pattern: string;
  kind: string;
  sample_filename: string;
  hit_count?: number;
  created_at?: string;
}

export interface TriageFixResult {
  ok: boolean;
  triage_id: number;
  learned_rules: AffixRule[];
}

function asStr(v: Object | undefined): string {
  return typeof v === 'string' ? v : '';
}

function asNum(v: Object | undefined): number {
  if (typeof v === 'number' && isFinite(v)) {
    return v;
  }
  return 0;
}

function asBool(v: Object | undefined): boolean {
  return v === true || v === 1;
}

function asStrArr(v: Object | undefined): string[] {
  if (!Array.isArray(v)) {
    return [];
  }
  const out: string[] = [];
  const arr = v as Object[];
  for (let i = 0; i < arr.length; i++) {
    if (typeof arr[i] === 'string') {
      out.push(arr[i] as string);
    }
  }
  return out;
}

function asFixLabels(v: Object | undefined): string[] {
  if (!Array.isArray(v)) {
    return [];
  }
  const out: string[] = [];
  const arr = v as Object[];
  for (let i = 0; i < arr.length; i++) {
    const it: Object = arr[i];
    if (typeof it === 'string') {
      out.push(it as string);
    } else if (it !== undefined && it !== null && typeof it === 'object') {
      const rec = it as Record<string, Object>;
      const lbl: string = asStr(rec['label']) || asStr(rec['action']);
      if (lbl.length > 0) {
        out.push(lbl);
      }
    }
  }
  return out;
}

export class ApiClient {
  private static base(overrideBase: string = ''): string {
    if (overrideBase.length > 0) {
      return overrideBase;
    }
    return Store.I.user.length > 0 ? Store.I.user : Store.I.amane;
  }

  /** 拉取服务端能力清单，动态同步预告片/管家/订阅池/插件槽位开关。 */
  static async loadCapabilities(overrideBase: string = ''): Promise<void> {
    const b: string = ApiClient.base(overrideBase);
    if (b.length === 0) {
      return;
    }
    const text: string = await httpGet(`${b}/api/v1/capabilities`, Store.I.token);
    const parsed = JSON.parse(text) as Record<string, Object>;
    if (parsed !== undefined && parsed !== null) {
      AppConfig.applyCapabilities(parsed);
    }
  }

  // ---------- 认证与扫码短码登录 ----------

  static async setupAdmin(baseUrl: string, username: string, password: string): Promise<Record<string, Object>> {
    const body: string = JSON.stringify({ username, password });
    const text: string = await httpPost(`${baseUrl}/api/v1/auth/setup`, '', body);
    return JSON.parse(text) as Record<string, Object>;
  }

  static async login(baseUrl: string, username: string, password: string, deviceName: string): Promise<LoginResult> {
    const body: string = JSON.stringify({
      username,
      password,
      device_name: deviceName,
      device_type: 'mobile'
    });
    const text: string = await httpPost(`${baseUrl}/api/v1/auth/login`, '', body);
    return JSON.parse(text) as LoginResult;
  }

  static async getPublicUsers(baseUrl: string): Promise<PublicUsersResult> {
    const clean: string = baseUrl.trim().replace(/\/+$/, '');
    const text: string = await httpGet(`${clean}/api/v1/auth/public-users`, '');
    const raw = JSON.parse(text) as Record<string, Object>;
    const items: PublicUserItem[] = [];
    if (Array.isArray(raw['items'])) {
      const arr = raw['items'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        items.push({
          id: asNum(r['id']),
          username: asStr(r['username']),
          display_name: asStr(r['display_name']) || asStr(r['username']),
          avatar_url: asStr(r['avatar_url'])
        });
      }
    }
    return { items, hidden_reason: asStr(raw['hidden_reason']) };
  }

  static async getAuthMe(overrideBase: string = '', overrideToken: string = ''): Promise<UserMeInfo> {
    const b: string = ApiClient.base(overrideBase);
    const tok: string = overrideToken.length > 0 ? overrideToken : Store.I.token;
    const text: string = await httpGet(`${b}/api/v1/auth/me`, tok);
    const r = JSON.parse(text) as Record<string, Object>;
    const allowedRaw = r['allowed_library_ids'];
    const allowedLibs: string[] | null = Array.isArray(allowedRaw) ? asStrArr(allowedRaw) : null;
    const budgetRaw = r['ai_daily_budget_usd'];
    const budget: number | null = typeof budgetRaw === 'number' && isFinite(budgetRaw) ? budgetRaw : null;
    return {
      user_id: asNum(r['user_id']) || asNum(r['id']),
      username: asStr(r['username']),
      display_name: asStr(r['display_name']) || asStr(r['username']),
      avatar_url: asStr(r['avatar_url']),
      role: asStr(r['role']) || 'viewer',
      is_disabled: asBool(r['is_disabled']),
      hidden_on_login: asBool(r['hidden_on_login']),
      allowed_library_ids: allowedLibs,
      can_download: r['can_download'] === undefined ? true : asBool(r['can_download']),
      can_use_ai: r['can_use_ai'] === undefined ? true : asBool(r['can_use_ai']),
      local_scope: asStr(r['local_scope']),
      ai_daily_budget_usd: budget,
      can_cast: r['can_cast'] === undefined ? true : asBool(r['can_cast']),
      can_edit_meta: asBool(r['can_edit_meta']),
      max_concurrent_sessions: asNum(r['max_concurrent_sessions'])
    };
  }

  static async logout(): Promise<void> {
    try {
      await httpPost(`${ApiClient.base()}/api/v1/auth/logout`, Store.I.token, '{}');
    } catch (_ignored) {
      // ignore network failure during local logout
    }
  }

  static async updateMyProfile(displayName: string, avatarUrl: string): Promise<Record<string, Object>> {
    const text: string = await httpPut(
      `${ApiClient.base()}/api/v1/users/me/profile`,
      Store.I.token,
      JSON.stringify({ display_name: displayName, avatar_url: avatarUrl })
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async changeMyPassword(oldPassword: string, newPassword: string): Promise<Record<string, Object>> {
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/users/me/password`,
      Store.I.token,
      JSON.stringify({ old_password: oldPassword, new_password: newPassword })
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async listMySessions(): Promise<SessionItem[]> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/auth/sessions`, Store.I.token);
    return ApiClient.parseSessionList(text);
  }

  static async listAdminSessions(activeOnly: boolean = true): Promise<SessionItem[]> {
    const text: string = await httpGet(
      `${ApiClient.base()}/api/v1/admin/sessions?active_only=${activeOnly ? 'true' : 'false'}`,
      Store.I.token
    );
    return ApiClient.parseSessionList(text);
  }

  private static parseSessionList(text: string): SessionItem[] {
    const raw = JSON.parse(text) as Record<string, Object>;
    const out: SessionItem[] = [];
    if (Array.isArray(raw['items'])) {
      const arr = raw['items'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        out.push({
          session_ref: asStr(r['session_ref']),
          user_id: asNum(r['user_id']),
          username: asStr(r['username']),
          display_name: asStr(r['display_name']) || asStr(r['username']),
          role: asStr(r['role']),
          device_name: asStr(r['device_name']) || '未命名设备',
          device_type: asStr(r['device_type']),
          ip: asStr(r['ip']),
          created_at: asStr(r['created_at']),
          last_seen_at: asStr(r['last_seen_at']),
          expires_at: asStr(r['expires_at']),
          revoked_at: asStr(r['revoked_at'])
        });
      }
    }
    return out;
  }

  static async revokeSession(sessionRef: string): Promise<void> {
    await httpDelete(`${ApiClient.base()}/api/v1/auth/sessions/${encodeURIComponent(sessionRef)}`, Store.I.token);
  }

  // ---------- 管理员多用户与工作台管理 ----------

  static async listUsers(): Promise<AdminUserItem[]> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/users`, Store.I.token);
    const raw = JSON.parse(text) as Record<string, Object>;
    const out: AdminUserItem[] = [];
    if (Array.isArray(raw['items'])) {
      const arr = raw['items'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        const allowedRaw = r['allowed_library_ids'];
        const allowedLibs: string[] | null = Array.isArray(allowedRaw) ? asStrArr(allowedRaw) : null;
        const budgetRaw = r['ai_daily_budget_usd'];
        const budget: number | null = typeof budgetRaw === 'number' && isFinite(budgetRaw) ? budgetRaw : null;
        out.push({
          id: asNum(r['id']),
          username: asStr(r['username']),
          display_name: asStr(r['display_name']) || asStr(r['username']),
          avatar_url: asStr(r['avatar_url']),
          role: asStr(r['role']) || 'viewer',
          is_disabled: asBool(r['is_disabled']),
          hidden_on_login: asBool(r['hidden_on_login']),
          allowed_library_ids: allowedLibs,
          can_download: r['can_download'] === undefined ? true : asBool(r['can_download']),
          can_use_ai: r['can_use_ai'] === undefined ? true : asBool(r['can_use_ai']),
          ai_daily_budget_usd: budget,
          can_cast: r['can_cast'] === undefined ? true : asBool(r['can_cast']),
          can_edit_meta: asBool(r['can_edit_meta']),
          max_concurrent_sessions: asNum(r['max_concurrent_sessions']),
          active_sessions: asNum(r['active_sessions']),
          created_at: asStr(r['created_at'])
        });
      }
    }
    return out;
  }

  static async createUser(payload: Object): Promise<Record<string, Object>> {
    const text: string = await httpPost(`${ApiClient.base()}/api/v1/users`, Store.I.token, JSON.stringify(payload));
    return JSON.parse(text) as Record<string, Object>;
  }

  static async updateUser(userId: number, patch: Object): Promise<Record<string, Object>> {
    const text: string = await httpPatch(
      `${ApiClient.base()}/api/v1/users/${userId}`,
      Store.I.token,
      JSON.stringify(patch)
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async deleteUser(userId: number): Promise<void> {
    await httpDelete(`${ApiClient.base()}/api/v1/users/${userId}`, Store.I.token);
  }

  static async resetUserPassword(userId: number, newPassword: string, revokeSessions: boolean = true): Promise<void> {
    await httpPost(
      `${ApiClient.base()}/api/v1/users/${userId}/reset-password`,
      Store.I.token,
      JSON.stringify({ new_password: newPassword, revoke_sessions: revokeSessions })
    );
  }

  static async disableUser(userId: number, disabled: boolean): Promise<void> {
    await httpPost(
      `${ApiClient.base()}/api/v1/users/${userId}/disable`,
      Store.I.token,
      JSON.stringify({ disabled })
    );
  }

  static async getAuthSettings(): Promise<AuthPolicySettings> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/admin/auth-settings`, Store.I.token);
    const raw = JSON.parse(text) as Record<string, Object>;
    const emptyRec: Record<string, Object> = {};
    const s = (raw['settings'] !== undefined && raw['settings'] !== null)
      ? (raw['settings'] as Record<string, Object>) : emptyRec;
    return {
      hide_users_on_wan: asBool(s['hide_users_on_wan']),
      hide_all_public_users: asBool(s['hide_all_public_users']),
      session_limit_policy: asStr(s['session_limit_policy']) || 'evict_oldest'
    };
  }

  static async updateAuthSettings(patch: Object): Promise<AuthPolicySettings> {
    const text: string = await httpPut(
      `${ApiClient.base()}/api/v1/admin/auth-settings`,
      Store.I.token,
      JSON.stringify(patch)
    );
    const raw = JSON.parse(text) as Record<string, Object>;
    const emptyRec: Record<string, Object> = {};
    const s = (raw['settings'] !== undefined && raw['settings'] !== null)
      ? (raw['settings'] as Record<string, Object>) : emptyRec;
    return {
      hide_users_on_wan: asBool(s['hide_users_on_wan']),
      hide_all_public_users: asBool(s['hide_all_public_users']),
      session_limit_policy: asStr(s['session_limit_policy']) || 'evict_oldest'
    };
  }

  static async getLanDiscoveryStatus(): Promise<LanDiscoveryAdminStatus> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/network/discovery`, Store.I.token);
    return ApiClient.parseLanDiscoveryAdmin(text);
  }

  static async updateLanDiscoveryConfig(patch: Object): Promise<LanDiscoveryAdminStatus> {
    const text: string = await httpPut(
      `${ApiClient.base()}/api/v1/network/discovery`,
      Store.I.token,
      JSON.stringify(patch)
    );
    return ApiClient.parseLanDiscoveryAdmin(text);
  }

  private static parseLanDiscoveryAdmin(text: string): LanDiscoveryAdminStatus {
    const raw = JSON.parse(text) as Record<string, Object>;
    const emptyRec: Record<string, Object> = {};
    const c = (raw['config'] !== undefined && raw['config'] !== null)
      ? (raw['config'] as Record<string, Object>) : emptyRec;
    const rt = (raw['runtime'] !== undefined && raw['runtime'] !== null)
      ? (raw['runtime'] as Record<string, Object>) : emptyRec;
    return {
      ok: asBool(raw['ok']),
      config: {
        enabled: asBool(c['enabled']),
        env_enabled: asBool(c['env_enabled']),
        server_id: asStr(c['server_id']),
        server_name: asStr(c['server_name']),
        port: asNum(c['port']),
        udp_port: asNum(c['udp_port']),
        mdns_enabled: asBool(c['mdns_enabled']),
        advertise_url: asStr(c['advertise_url']),
        wan_url: asStr(c['wan_url']),
        share_wan_url: asBool(c['share_wan_url'])
      },
      runtime: {
        udp_running: asBool(rt['udp_running']),
        udp_bound_port: asNum(rt['udp_bound_port']),
        udp_error: asStr(rt['udp_error']),
        mdns_running: asBool(rt['mdns_running']),
        mdns_backend: asStr(rt['mdns_backend']),
        mdns_error: asStr(rt['mdns_error']),
        local_ips: asStrArr(rt['local_ips'])
      }
    };
  }

  static async createQrSession(baseUrl: string, deviceName: string = 'AVera HarmonyOS'): Promise<QrCreateResult> {
    const text: string = await httpPost(
      `${baseUrl}/api/v1/auth/qr/create`,
      '',
      JSON.stringify({ device_name: deviceName })
    );
    return JSON.parse(text) as QrCreateResult;
  }

  static async pollQrSession(baseUrl: string, code: string): Promise<QrPollResult> {
    const text: string = await httpGet(
      `${baseUrl}/api/v1/auth/qr/poll?code=${encodeURIComponent(code)}`,
      ''
    );
    return JSON.parse(text) as QrPollResult;
  }

  static async approveQrSession(code: string): Promise<Record<string, Object>> {
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/auth/qr/approve`,
      Store.I.token,
      JSON.stringify({ code })
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  // ---------- 云端用户偏好 ----------

  static async getUserPreferences(): Promise<UserPreferencesResult> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/user/preferences`, Store.I.token);
    return JSON.parse(text) as UserPreferencesResult;
  }

  static async updateUserPreferences(patch: Record<string, Object>): Promise<UserPreferencesResult> {
    const text: string = await httpPut(
      `${ApiClient.base()}/api/v1/user/preferences`,
      Store.I.token,
      JSON.stringify(patch)
    );
    return JSON.parse(text) as UserPreferencesResult;
  }

  // ---------- 短期 HMAC 签名视频流 ----------

  static async listStreams(itemId: number): Promise<StreamList> {
    const text: string = await httpGet(
      `${ApiClient.base()}/api/user/streams/${encodeURIComponent(Store.I.playbackSource)}/${itemId}`,
      Store.I.token
    );
    return JSON.parse(text) as StreamList;
  }

  // ---------- 自治管家（战报卡片 + 次级详情处理页） ----------

  static async getCaretakerDigest(): Promise<CaretakerDigest> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/caretaker/digest`, Store.I.token);
    const raw = JSON.parse(text) as Record<string, Object>;
    const jobs: CaretakerJob[] = [];
    if (Array.isArray(raw['jobs'])) {
      const arr = raw['jobs'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        jobs.push({
          job_id: asStr(r['job_id']),
          name: asStr(r['name']),
          category: asStr(r['category']),
          enabled: asBool(r['enabled']),
          schedule_mode: asStr(r['schedule_mode']),
          sla_minutes: asNum(r['sla_minutes']),
          state: asStr(r['state']),
          last_run_at: asStr(r['last_run_at']),
          last_summary: asStr(r['last_summary']),
          last_error: asStr(r['last_error'])
        });
      }
    }
    const runs: CaretakerRun[] = [];
    if (Array.isArray(raw['recent_runs'])) {
      const arr = raw['recent_runs'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        runs.push({
          id: asNum(r['id']),
          job_id: asStr(r['job_id']),
          status: asStr(r['status']),
          summary: asStr(r['summary']),
          started_at: asStr(r['started_at']),
          finished_at: asStr(r['finished_at'])
        });
      }
    }
    const incidents: CaretakerIncident[] = [];
    if (Array.isArray(raw['open_incidents'])) {
      const arr = raw['open_incidents'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        incidents.push({
          id: asNum(r['id']),
          job_id: asStr(r['job_id']),
          severity: asStr(r['severity']),
          status: asStr(r['status']),
          reason_human: asStr(r['reason_human']),
          impact_scope: asStr(r['impact_scope']),
          actionable_fixes: asStrArr(r['actionable_fixes']),
          created_at: asStr(r['created_at'])
        });
      }
    }
    return {
      ok: asBool(raw['ok']),
      headline: asStr(raw['headline']),
      healthy_jobs: asNum(raw['healthy_jobs']),
      total_jobs: asNum(raw['total_jobs']),
      open_incidents_count: asNum(raw['open_incidents_count']),
      open_triage_count: asNum(raw['open_triage_count']),
      jobs,
      recent_runs: runs,
      open_incidents: incidents
    };
  }

  static async runCaretakerJob(jobId: string): Promise<Record<string, Object>> {
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/caretaker/jobs/${encodeURIComponent(jobId)}/run`,
      Store.I.token,
      '{}',
      45000
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async updateCaretakerJob(
    jobId: string,
    enabled: boolean,
    scheduleMode: string
  ): Promise<Record<string, Object>> {
    const text: string = await httpPut(
      `${ApiClient.base()}/api/v1/caretaker/jobs/${encodeURIComponent(jobId)}`,
      Store.I.token,
      JSON.stringify({ enabled, schedule_mode: scheduleMode })
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async getCaretakerIncidentDiagnostics(incidentId: number): Promise<string> {
    return httpGet(
      `${ApiClient.base()}/api/v1/caretaker/incidents/${incidentId}/diagnostics`,
      Store.I.token
    );
  }

  // ---------- 分来源订阅池、子池策略与墓碑台账 ----------

  static async downloadQueue(tab: string, offset: number, limit: number): Promise<DownloadQueuePage> {
    const data: string = await httpGet(`${ApiClient.base()}/api/v1/downloads?tab=${encodeURIComponent(tab)}&offset=${offset}&limit=${limit}`, Store.I.token);
    const raw = JSON.parse(data) as Record<string, Object>;
    if (!Array.isArray(raw['items'])) {
      throw new Error('unsupported 404');
    }
    const items: DownloadQueueEntry[] = [];
    const rows = raw['items'] as Record<string, Object>[];
    for (const row of rows) {
      const progress: number = typeof row['progress'] === 'number' ? asNum(row['progress']) : -1;
      items.push({
        task_id: asStr(row['task_id']), title: asStr(row['title']), canonical_key: asStr(row['canonical_key']),
        state: asStr(row['state']), reason: asStr(row['reason']), paused: asBool(row['paused']),
        migration_hold: asBool(row['migration_hold']), priority: asNum(row['priority']),
        progress: progress, revision: asNum(row['revision']), actions: asStrArr(row['actions'])
      });
    }
    const counts = raw['counts'] as Record<string, number>;
    return {
      items: items, total: asNum(raw['total']), can_download: asBool(raw['can_download']),
      dispatch_enabled: asBool(raw['dispatch_enabled']), counts: counts
    };
  }

  static async changeDownload(id: string, action: string, revision: number): Promise<void> {
    const body: DownloadTaskAction = { action: action, revision: revision };
    const text: string = await httpPost(`${ApiClient.base()}/api/v1/downloads/tasks/${encodeURIComponent(id)}`,
      Store.I.token, JSON.stringify(body));
    const task = JSON.parse(text) as Record<string, Object>;
    if (asStr(task['task_id']) !== id) {
      throw new Error('未确认处理结果，请刷新后核对');
    }
  }

  static async downloadChoices(): Promise<DownloadChoices> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/downloads/choices`, Store.I.token);
    const raw = JSON.parse(text) as Record<string, Object>;
    if (raw === undefined || raw === null || typeof raw !== 'object') {
      throw new Error('unsupported 404');
    }
    const hasServices: boolean = Array.isArray(raw['services']);
    const hasRoutes: boolean = raw['routes'] !== undefined && raw['routes'] !== null && typeof raw['routes'] === 'object';
    if (!hasServices && !hasRoutes) {
      throw new Error('unsupported 404');
    }
    const emptyRec: Record<string, Object> = {};
    const rObj: Record<string, Object> = hasRoutes ? (raw['routes'] as Record<string, Object>) : emptyRec;
    const services: DownloadServiceOption[] = [];
    if (hasServices) {
      const arr = raw['services'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const entry = arr[i];
        if (entry !== undefined && entry !== null && typeof entry === 'object') {
          const rec = entry as Record<string, Object>;
          const id: string = asStr(rec['id']).trim();
          const name: string = asStr(rec['name']).trim() || id;
          if (id.length > 0) {
            services.push({ id, name });
          }
        }
      }
    }
    return {
      routes: {
        magnet: asStr(rObj['magnet']).trim(),
        ed2k: asStr(rObj['ed2k']).trim()
      },
      services,
      dispatch_enabled: asBool(raw['dispatch_enabled'])
    };
  }

  static async selectDownload(
    itemId: number,
    selectedUri: string,
    provider: string,
    useRoute: boolean
  ): Promise<DownloadSelectionResult> {
    const body: DownloadSelectionBody = {
      item_id: itemId,
      selected_uri: selectedUri,
      provider: provider,
      use_route: useRoute
    };
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/downloads/selections`,
      Store.I.token,
      JSON.stringify(body)
    );
    const raw = JSON.parse(text) as Record<string, Object>;
    if (raw === undefined || raw === null || typeof raw !== 'object' || typeof raw['created'] !== 'boolean') {
      throw new Error('未确认加入结果，请先在下载中心核对原任务');
    }
    const taskRaw = raw['task'];
    if (taskRaw === undefined || taskRaw === null || typeof taskRaw !== 'object') {
      throw new Error('未确认加入结果，请先在下载中心核对原任务');
    }
    const taskRec = taskRaw as Record<string, Object>;
    const state: string = asStr(taskRec['state']).trim();
    if (state.length === 0) {
      throw new Error('未确认加入结果，请先在下载中心核对原任务');
    }
    return {
      created: asBool(raw['created']),
      task: {
        state,
        title: asStr(taskRec['title'])
      }
    };
  }

  static async listPoolChannels(): Promise<PoolChannelsResult> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/pool/channels`, Store.I.token);
    const raw = JSON.parse(text) as Record<string, Object>;
    const channels: PoolChannelInfo[] = [];
    if (Array.isArray(raw['channels'])) {
      const arr = raw['channels'] as Object[];
      const emptyRec: Record<string, Object> = {};
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        const fObj = (r['auto_push_filters'] !== undefined && r['auto_push_filters'] !== null)
          ? (r['auto_push_filters'] as Record<string, Object>) : emptyRec;
        channels.push({
          channel: asStr(r['channel']),
          name: asStr(r['name']) || asStr(r['channel']),
          is_builtin: asBool(r['is_builtin']),
          read_only: asBool(r['read_only']),
          enabled: r['enabled'] === undefined ? true : asBool(r['enabled']),
          dispatch_mode: asStr(r['dispatch_mode']) || 'manual_review',
          poll_interval_minutes: asNum(r['poll_interval_minutes']),
          auto_push_filters: {
            blocked_keywords: asStrArr(fObj['blocked_keywords']),
            skip_compilations: fObj['skip_compilations'] === undefined ? true : asBool(fObj['skip_compilations']),
            max_per_run: asNum(fObj['max_per_run']) || 10,
            require_links: asBool(fObj['require_links'])
          },
          pending_count: asNum(r['pending_count']),
          wanted_count: asNum(r['wanted_count']),
          updated_at: asStr(r['updated_at'])
        });
      }
    }
    return {
      ok: asBool(raw['ok']),
      channels,
      total: asNum(raw['total'])
    };
  }

  static async updatePoolChannel(channel: string, patch: Object): Promise<Record<string, Object>> {
    const text: string = await httpPut(
      `${ApiClient.base()}/api/v1/pool/channels/${encodeURIComponent(channel)}`,
      Store.I.token,
      JSON.stringify(patch)
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async batchDecidePoolItems(
    itemIds: number[],
    decision: string,
    reason: string = 'batch_triage',
    triggerAction: string = '',
    selectedUri: string = ''
  ): Promise<PoolBatchDecideResult> {
    const body: PoolBatchDecideBody = {
      item_ids: itemIds,
      decision,
      reason
    };
    if (triggerAction.length > 0) {
      body.trigger_action = triggerAction;
      if (selectedUri) body.selected_uri = selectedUri;
    }
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/pool/items/batch-decide`,
      Store.I.token,
      JSON.stringify(body)
    );
    const raw = JSON.parse(text) as Record<string, Object>;
    const failed: number[] = [];
    if (Array.isArray(raw['receipts'])) {
      const receipts = raw['receipts'] as Record<string, Object>[];
      for (const receipt of receipts) {
        if (!asBool(receipt['ok'])) failed.push(asNum(receipt['item_id']));
      }
    } else if (Array.isArray(raw['failed_ids'])) {
      const fArr = raw['failed_ids'] as Object[];
      for (let i = 0; i < fArr.length; i++) {
        failed.push(asNum(fArr[i]));
      }
    }
    return {
      ok: asBool(raw['ok']),
      decision: asStr(raw['decision']) || decision,
      updated_count: asNum(raw['succeeded'] ?? raw['updated_count']),
      failed_ids: failed
    };
  }

  static async listReceivingTools(): Promise<PoolTool[]> {
    const text = await httpGet(`${ApiClient.base()}/api/v1/pool/tools`, Store.I.token);
    const row = JSON.parse(text) as Record<string, Object>;
    return Array.isArray(row['items']) ? row['items'] as PoolTool[] : [];
  }

  static async setPoolTarget(id: number, target: PoolTarget | null): Promise<boolean> {
    const body: PoolTargetBody = { target };
    const text = await httpPut(`${ApiClient.base()}/api/v1/pool/items/${id}/target`,
      Store.I.token, JSON.stringify(body));
    return asBool((JSON.parse(text) as Record<string, Object>)['target_met']);
  }

  static async retryPoolDelivery(id: number): Promise<void> {
    await httpPost(`${ApiClient.base()}/api/v1/pool/items/${id}/retry-delivery`, Store.I.token, '{}');
  }

  static async listPoolItems(
    sourceChannel: string = '',
    state: string = '',
    limit: number = 80,
    offset: number = 0,
    search: string = ''
  ): Promise<PoolListResult> {
    const qs: string[] = [`limit=${limit}`, `offset=${offset}`];
    if (search.trim()) qs.push(`search=${encodeURIComponent(search.trim())}`);
    if (sourceChannel.length > 0) {
      qs.push(`source_channel=${encodeURIComponent(sourceChannel)}`);
    }
    if (state.length > 0) {
      qs.push(`state=${encodeURIComponent(state)}`);
    }
    const text: string = await httpGet(
      `${ApiClient.base()}/api/v1/pool/items?${qs.join('&')}`,
      Store.I.token
    );
    const raw = JSON.parse(text) as Record<string, Object>;
    const items: PoolItem[] = [];
    if (Array.isArray(raw['items'])) {
      const arr = raw['items'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        const emptyRec: Record<string, Object> = {};
        const pObj: Record<string, Object> = (r['payload'] !== undefined && r['payload'] !== null)
          ? (r['payload'] as Record<string, Object>) : emptyRec;
        const cmpObj: Record<string, Object> = (pObj['compare'] !== undefined && pObj['compare'] !== null)
          ? (pObj['compare'] as Record<string, Object>) : emptyRec;
        const compare: PoolCompareInfo = {
          current_label: asStr(cmpObj['current_label']),
          current_score: asNum(cmpObj['current_score']),
          incoming_label: asStr(cmpObj['incoming_label']),
          incoming_score: asNum(cmpObj['incoming_score'])
        };
        let parsedLinks: PoolLinkCandidate[] | undefined = undefined;
        if (Array.isArray(r['links'])) {
          parsedLinks = [];
          const lArr = r['links'] as Object[];
          for (let j = 0; j < lArr.length; j++) {
            const entry = lArr[j];
            if (typeof entry === 'string') {
              const u: string = (entry as string).trim();
              if (u.length > 0) {
                parsedLinks.push({ uri: u, label: '', size_text: '' });
              }
            } else if (entry !== undefined && entry !== null && typeof entry === 'object') {
              const lRec = entry as Record<string, Object>;
              const u: string = asStr(lRec['uri']).trim();
              if (u.length > 0) {
                parsedLinks.push({
                  uri: u,
                  label: asStr(lRec['label']).trim(),
                  size_text: asStr(lRec['size_text']).trim()
                });
              }
            }
          }
        }
        items.push({
          id: asNum(r['id']),
          canonical_key: asStr(r['canonical_key']),
          source_channel: asStr(r['source_channel']),
          source_label: asStr(r['source_label']),
          wait_target: r['wait_target'] ? r['wait_target'] as PoolTarget : undefined,
          target_met: asBool(r['target_met']),
          delivery: r['delivery'] ? r['delivery'] as PoolReceipt : undefined,
          links: parsedLinks,
          state: asStr(r['state']),
          title: asStr(r['title']),
          ingest_note: asStr(r['ingest_note']),
          created_at: asStr(r['created_at']),
          updated_at: asStr(r['updated_at']),
          payload: {
            poster_url: asStr(pObj['poster_url']),
            score: asNum(pObj['score']),
            version_tags: asStrArr(pObj['version_tags']),
            file_size: asNum(pObj['file_size']),
            links: asStrArr(pObj['links']),
            title: asStr(pObj['title']),
            compare
          }
        });
      }
    }
    const counts: Record<string, number> = {};
    const cObj = raw['counts_by_state'];
    if (cObj !== undefined && cObj !== null && typeof cObj === 'object') {
      const cRec = cObj as Record<string, Object>;
      const keys = Object.keys(cRec);
      for (let i = 0; i < keys.length; i++) {
        counts[keys[i]] = asNum(cRec[keys[i]]);
      }
    }
    return {
      ok: asBool(raw['ok']),
      items,
      total: asNum(raw['total']),
      counts_by_state: counts
    };
  }

  static async decidePoolItem(
    itemId: number,
    decision: string,
    reason: string = 'user_swipe'
  ): Promise<Record<string, Object>> {
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/pool/items/${itemId}/decide`,
      Store.I.token,
      JSON.stringify({ decision, reason })
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async listPoolTombstones(): Promise<PoolTombstone[]> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/pool/tombstones`, Store.I.token);
    const raw = JSON.parse(text) as Record<string, Object>;
    const out: PoolTombstone[] = [];
    if (Array.isArray(raw['items'])) {
      const arr = raw['items'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        out.push({
          canonical_key: asStr(r['canonical_key']),
          reason: asStr(r['reason']),
          source_channel: asStr(r['source_channel']),
          created_at: asStr(r['created_at'])
        });
      }
    }
    return out;
  }

  static async restorePoolTombstone(canonicalKey: string): Promise<Record<string, Object>> {
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/pool/tombstones/${encodeURIComponent(canonicalKey)}/restore`,
      Store.I.token,
      '{}'
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  // ---------- 刮削异常分诊收件箱 & 前后缀自学习 ----------

  static async listTriageInbox(status: string = 'open'): Promise<TriageInboxResult> {
    const text: string = await httpGet(
      `${ApiClient.base()}/api/v1/triage/inbox?status=${encodeURIComponent(status)}`,
      Store.I.token
    );
    const raw = JSON.parse(text) as Record<string, Object>;
    const items: TriageItem[] = [];
    if (Array.isArray(raw['items'])) {
      const arr = raw['items'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        items.push({
          id: asNum(r['id']),
          file_path: asStr(r['file_path']),
          library_key: asStr(r['library_key']),
          guessed_number: asStr(r['guessed_number']) || asStr(r['extracted_number']),
          status: asStr(r['status']),
          reason_code: asStr(r['reason_code']),
          reason_human: asStr(r['reason_human']),
          impact_scope: asStr(r['impact_scope']),
          suggested_fixes: asFixLabels(r['suggested_fixes']),
          updated_at: asStr(r['updated_at'])
        });
      }
    }
    return { items, total: asNum(raw['total']) };
  }

  static async fixTriageItem(
    triageId: number,
    manualNumber: string,
    learnAffix: boolean = true
  ): Promise<TriageFixResult> {
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/triage/${triageId}/fix`,
      Store.I.token,
      JSON.stringify({ manual_number: manualNumber, learn_affix: learnAffix }),
      45000
    );
    return JSON.parse(text) as TriageFixResult;
  }

  static async markTriageNonStandard(triageId: number, title: string = ''): Promise<Record<string, Object>> {
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/triage/${triageId}/non-standard`,
      Store.I.token,
      JSON.stringify({ title })
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async getTriageDiagnostics(triageId: number): Promise<string> {
    return httpGet(`${ApiClient.base()}/api/v1/triage/${triageId}/diagnostics`, Store.I.token);
  }

  static async listScraperAffixes(): Promise<AffixRule[]> {
    const text: string = await httpGet(`${ApiClient.base()}/api/v1/scraper/affixes`, Store.I.token);
    const raw = JSON.parse(text) as Record<string, Object>;
    const out: AffixRule[] = [];
    if (Array.isArray(raw['items'])) {
      const arr = raw['items'] as Object[];
      for (let i = 0; i < arr.length; i++) {
        const r = arr[i] as Record<string, Object>;
        out.push({
          id: asNum(r['id']),
          pattern: asStr(r['pattern']),
          kind: asStr(r['kind']),
          sample_filename: asStr(r['sample_filename']),
          hit_count: asNum(r['hit_count']),
          created_at: asStr(r['created_at'])
        });
      }
    }
    return out;
  }

  static async addScraperAffix(pattern: string, kind: string = 'prefix', sample: string = ''): Promise<Record<string, Object>> {
    const text: string = await httpPost(
      `${ApiClient.base()}/api/v1/scraper/affixes`,
      Store.I.token,
      JSON.stringify({ pattern, kind, sample_filename: sample })
    );
    return JSON.parse(text) as Record<string, Object>;
  }

  static async deleteScraperAffix(ruleId: number): Promise<Record<string, Object>> {
    const text: string = await httpDelete(
      `${ApiClient.base()}/api/v1/scraper/affixes/${ruleId}`,
      Store.I.token
    );
    return JSON.parse(text) as Record<string, Object>;
  }
}
