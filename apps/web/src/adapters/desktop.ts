import { isTauriRuntime } from './transport';

export interface NativeMpvInfo {
  available: boolean;
  version: string;
  vo: string;
  hwdec: string;
  lib_path: string;
  embedded_surface: boolean;
}

export interface NativeMpvState {
  active: boolean;
  playing: boolean;
  paused: boolean;
  position: number;
  duration: number;
  volume: number;
  muted: boolean;
  speed: number;
  video_codec: string;
  audio_codec: string;
  width: number;
  height: number;
  hwdec_current: string;
  sub_delay: number;
  media_title: string;
  eof: boolean;
  error: string;
}

export interface NativeMpvLoadParams {
  url: string;
  title: string;
  startSec?: number;
  subtitleUrl?: string;
  smbPath?: string;
  authToken?: string;
  hwdec?: string;
  vo?: string;
}

export interface DiscoveredServer {
  service: string;
  server_id: string;
  server_name: string;
  version: string;
  port: number;
  url: string;
  sender_ip: string;
  advertise_url?: string | null;
  wan_url?: string | null;
  sandbox_mode?: boolean;
  setup_required?: boolean;
  via: 'udp' | 'http-subnet' | 'http-direct' | string;
  latency_ms: number;
}

export interface NativeHttpRequestPayload {
  url: string;
  method: string;
  headers: Record<string, string>;
  body?: string;
  timeout_ms?: number;
}

export interface NativeHttpResponsePayload {
  ok: boolean;
  status: number;
  headers: Record<string, string>;
  body: string;
  error?: string | null;
}

export interface DesktopWindowBridge {
  isDesktop: boolean;
  minimize: () => Promise<void>;
  toggleMaximize: () => Promise<void>;
  close: () => Promise<void>;
  startDragging: () => Promise<void>;
  setAlwaysOnTop: (on: boolean) => Promise<void>;
  bossMuteAndMinimize: () => Promise<boolean>;
  readKeyringToken: (service: string, account: string) => Promise<string | null>;
  writeKeyringToken: (service: string, account: string, token: string) => Promise<boolean>;
  deleteKeyringToken: (service: string, account: string) => Promise<boolean>;
  getMpvInfo: () => Promise<NativeMpvInfo | null>;
  mpvLoad: (params: NativeMpvLoadParams) => Promise<{ ok: boolean; error?: string; used_smb?: boolean } | null>;
  mpvCommand: (action: string, value?: number | string | boolean) => Promise<boolean>;
  mpvGetState: () => Promise<NativeMpvState | null>;
  mpvStop: () => Promise<void>;
  openExternalPlayer: (player: 'mpv' | 'potplayer' | 'iina' | 'system', target: string) => Promise<boolean>;
  checkLocalPathExists: (localPath: string) => Promise<boolean>;
  lanDiscover: (forceSubnet?: boolean, timeoutMs?: number) => Promise<DiscoveredServer[]>;
  httpRequest: (payload: NativeHttpRequestPayload) => Promise<NativeHttpResponsePayload | null>;
}

async function tauriInvoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (!isTauriRuntime()) return null;
  try {
    const internals = (window as unknown as {
      __TAURI_INTERNALS__?: { invoke?: (c: string, a?: Record<string, unknown>) => Promise<T> };
    }).__TAURI_INTERNALS__;
    if (internals?.invoke) {
      return await internals.invoke(cmd, args);
    }
  } catch {
    // fallback silently when running in Web or command unavailable
  }
  return null;
}

export const KEYRING_SERVICE = 'io.github.dogmicats.avera';
export const KEYRING_ACCOUNT_TOKEN = 'session_bearer_token';

/**
 * AVera Tauri 2 桌面桥接（Web 下静默降级，保证 95%+ 代码同源）：
 * - 系统钥匙串：avera_keyring_{get,set,delete}
 * - 窗口控制与无边框沉浸窗、置顶迷你小窗、纯静音最小化老板键
 * - 原生 libmpv 零转码硬解播放器 IPC（支持 MKV HEVC 10bit + ASS 字幕 + LAN SMB 直通）
 */
export const desktopBridge: DesktopWindowBridge = {
  get isDesktop() {
    return isTauriRuntime();
  },
  async minimize() {
    const ok = await tauriInvoke<boolean>('avera_window_minimize');
    if (!ok) await tauriInvoke('plugin:window|minimize');
  },
  async toggleMaximize() {
    const ok = await tauriInvoke<boolean>('avera_window_toggle_maximize');
    if (!ok) await tauriInvoke('plugin:window|toggle_maximize');
  },
  async close() {
    const ok = await tauriInvoke<boolean>('avera_window_close');
    if (!ok) await tauriInvoke('plugin:window|close');
  },
  async startDragging() {
    await tauriInvoke('avera_window_start_dragging');
  },
  async setAlwaysOnTop(on: boolean) {
    const ok = await tauriInvoke<boolean>('avera_window_set_always_on_top', { on });
    if (!ok) await tauriInvoke('plugin:window|set_always_on_top', { value: on });
  },
  async bossMuteAndMinimize() {
    const res = await tauriInvoke<boolean>('avera_boss_hide');
    return Boolean(res);
  },
  async readKeyringToken(service: string, account: string) {
    return tauriInvoke<string | null>('avera_keyring_get', { service, account });
  },
  async writeKeyringToken(service: string, account: string, token: string) {
    const res = await tauriInvoke<boolean>('avera_keyring_set', { service, account, token });
    return Boolean(res);
  },
  async deleteKeyringToken(service: string, account: string) {
    const res = await tauriInvoke<boolean>('avera_keyring_delete', { service, account });
    return Boolean(res);
  },
  async getMpvInfo() {
    return tauriInvoke<NativeMpvInfo>('avera_mpv_info');
  },
  async mpvLoad(params: NativeMpvLoadParams) {
    return tauriInvoke<{ ok: boolean; error?: string; used_smb?: boolean }>('avera_mpv_load', {
      payload: {
        url: params.url,
        title: params.title,
        start_sec: params.startSec ?? 0,
        subtitle_url: params.subtitleUrl ?? '',
        smb_path: params.smbPath ?? '',
        auth_token: params.authToken ?? '',
        hwdec: params.hwdec ?? 'auto-safe',
        vo: params.vo ?? 'gpu-next',
      },
    });
  },
  async mpvCommand(action: string, value?: number | string | boolean) {
    const res = await tauriInvoke<boolean>('avera_mpv_command', {
      action,
      value: value ?? null,
    });
    return Boolean(res);
  },
  async mpvGetState() {
    return tauriInvoke<NativeMpvState>('avera_mpv_state');
  },
  async mpvStop() {
    await tauriInvoke('avera_mpv_command', { action: 'stop', value: null });
  },
  async openExternalPlayer(player: 'mpv' | 'potplayer' | 'iina' | 'system', target: string) {
    const res = await tauriInvoke<boolean>('avera_open_external', { player, target });
    return Boolean(res);
  },
  async checkLocalPathExists(localPath: string) {
    if (!localPath) return false;
    const res = await tauriInvoke<boolean>('avera_check_local_path', { path: localPath });
    return Boolean(res);
  },
  async lanDiscover(forceSubnet = false, timeoutMs = 900) {
    const res = await tauriInvoke<DiscoveredServer[]>('avera_lan_discover', {
      forceSubnet,
      timeoutMs,
    });
    return Array.isArray(res) ? res : [];
  },
  async httpRequest(payload: NativeHttpRequestPayload) {
    return tauriInvoke<NativeHttpResponsePayload>('avera_http_request', { payload });
  },
};
