import type { AuthUser, ClientConfig, ServerCapabilities } from '@/types/amane';
import { recordApiDiagnostic } from '@/state/diagnosticsBuffer';
import { desktopBridge, KEYRING_ACCOUNT_TOKEN, KEYRING_SERVICE, type DiscoveredServer } from './desktop';

export type ConnectionMode = 'proxy' | 'direct' | 'demo';

export interface TransportConfig {
  mode: ConnectionMode;
  /** Web 同源/代理模式下默认 '.'（产出相对路径 ./api/...，兼容任意子路径反代）；Desktop 默认局域网地址 */
  serverBase: string;
  /** 可选公网反代/域名备用地址（LAN / WAN 双线自动并行测通） */
  wanBase: string;
  /** 记住的永久服务端 server_id，用于路由器重启换 IP 时 1 秒后台自愈找回 */
  serverId?: string;
  /** 兼容旧字段别名，统一指向 serverBase */
  userBase: string;
  /** Desktop Bearer Token（仅内存 + 系统钥匙串，严禁写入 localStorage） */
  token: string;
  /** Web HttpOnly Cookie 会话所需的 CSRF Token（仅存内存） */
  csrfToken: string;
  rememberSession: boolean;
}

const CFG_KEY = 'avera.web.transport.v2';
const KEYRING_REVOKED_KEY = 'avera.web.keyring.revoked.v1';

export class TransportError extends Error {
  status: number;
  retryAfter?: number;
  constructor(status: number, message: string, retryAfter?: number) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;
}

function defaultConfig(): TransportConfig {
  const desktop = isTauriRuntime();
  const base = desktop ? 'http://127.0.0.1:8780' : '.';
  return {
    mode: desktop ? 'direct' : 'proxy',
    serverBase: base,
    wanBase: '',
    serverId: '',
    userBase: base,
    token: '',
    csrfToken: '',
    rememberSession: true,
  };
}

class TransportAdapterImpl {
  private cfg: TransportConfig;
  private activeBase: string;
  private activeRoute: 'same-origin' | 'lan' | 'wan' = 'same-origin';
  private playbackSource = 'local';
  private listeners = new Set<() => void>();
  private keyringHydrated = false;
  private readonly measureQueue: string[] = [];
  private measuringResources = false;
  private keyringOp: Promise<void> = Promise.resolve();
  private sessionGeneration = 0;

  constructor() {
    this.cfg = this.loadPersisted();
    this.activeBase = this.normalizeBase(this.cfg.serverBase);
    this.activeRoute = this.activeBase === '.' ? 'same-origin' : 'lan';
  }

  private loadPersisted(): TransportConfig {
    const base = defaultConfig();
    try {
      const raw = localStorage.getItem(CFG_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as Partial<TransportConfig>;
        if (parsed.mode) base.mode = parsed.mode;
        if (typeof parsed.serverBase === 'string' && parsed.serverBase) {
          base.serverBase = parsed.serverBase;
          base.userBase = parsed.serverBase;
        } else if (typeof parsed.userBase === 'string' && parsed.userBase) {
          base.serverBase = parsed.userBase;
          base.userBase = parsed.userBase;
        }
        if (typeof parsed.wanBase === 'string') base.wanBase = parsed.wanBase;
        if (typeof parsed.serverId === 'string') base.serverId = parsed.serverId;
        if (typeof parsed.rememberSession === 'boolean') base.rememberSession = parsed.rememberSession;
      }
    } catch {
      // ignore storage errors
    }
    // 桌面端绝不能落入 Web 相对路径 proxy 模式，也自动修复残留的虚拟 TUN/Docker 死地址 (172.16-31.x)
    if (isTauriRuntime()) {
      if (base.mode === 'proxy') {
        base.mode = 'direct';
      }
      if (!base.serverBase || base.serverBase === '.' || /^http:\/\/172\.(1[6-9]|2\d|3[01])\./.test(base.serverBase)) {
        base.serverBase = 'http://127.0.0.1:8780';
        base.userBase = base.serverBase;
      }
    }
    // Web 端始终安全优先：绝不从 localStorage 读明文 token
    return base;
  }

  /** Desktop 端启动时从系统原生钥匙串（Windows 凭据管理器 / macOS Keychain）恢复 Bearer Token */
  async hydrateKeyring(): Promise<string> {
    if (this.keyringHydrated) return this.cfg.token;
    this.keyringHydrated = true;
    if (!isTauriRuntime()) return this.cfg.token;
    const generation = this.sessionGeneration;
    await this.keyringOp;
    try {
      if (localStorage.getItem(KEYRING_REVOKED_KEY) === '1') return this.cfg.token;
    } catch {
      return this.cfg.token;
    }
    const tok = await desktopBridge.readKeyringToken(KEYRING_SERVICE, KEYRING_ACCOUNT_TOKEN);
    if (generation === this.sessionGeneration && tok && tok.trim()) {
      this.cfg = { ...this.cfg, token: tok.trim() };
      this.notify();
    }
    return this.cfg.token;
  }

  /** 局域网零配置自动发现（Desktop 走原生 UDP 8781 + /24 并发兜底；Web 仅探测同源 ./api/v1/discover 避免跨源 CORS 噪音） */
  async discoverLanServers(forceSubnet = false): Promise<DiscoveredServer[]> {
    if (isTauriRuntime()) {
      return desktopBridge.lanDiscover(forceSubnet, forceSubnet ? 1200 : 1000);
    }
    const candidates = ['.'];
    const found: DiscoveredServer[] = [];
    const seen = new Set<string>();
    await Promise.all(
      candidates.map(async (base) => {
        const t0 = performance.now();
        const ctrl = new AbortController();
        const tm = window.setTimeout(() => ctrl.abort(), 1400);
        try {
          const url = base === '.' ? './api/v1/discover' : `${base}/api/v1/discover`;
          const r = await fetch(url, { signal: ctrl.signal });
          if (!r.ok) return;
          const d = (await r.json()) as Record<string, unknown>;
          if (d.service !== 'AVera') return;
          const sid = String(d.server_id || base);
          if (seen.has(sid)) return;
          seen.add(sid);
          const resolvedUrl =
            base === '.'
              ? typeof window !== 'undefined'
                ? window.location.origin
                : '.'
              : String(d.advertise_url || base);
          found.push({
            service: 'AVera',
            server_id: sid,
            server_name: String(d.server_name || 'AVera Server'),
            version: String(d.version || ''),
            port: Number(d.port || 8780),
            url: resolvedUrl,
            sender_ip: base === '.' ? 'same-origin' : '127.0.0.1',
            advertise_url: typeof d.advertise_url === 'string' ? d.advertise_url : null,
            wan_url: typeof d.wan_url === 'string' ? d.wan_url : null,
            sandbox_mode: Boolean(d.sandbox_mode),
            setup_required: Boolean(d.setup_required),
            via: 'http-direct',
            latency_ms: Math.round(performance.now() - t0),
          });
        } catch {
          // ignore unreachable candidate
        } finally {
          window.clearTimeout(tm);
        }
      }),
    );
    return found.sort((a, b) => a.latency_ms - b.latency_ms);
  }

  /** LAN / WAN 双线并行测通 + 换 IP 自动按 server_id 自愈找回 */
  async probeBestRoute(): Promise<string> {
    if (this.cfg.mode === 'proxy') {
      this.activeBase = '.';
      this.activeRoute = 'same-origin';
      return '.';
    }
    const lan = this.normalizeBase(this.cfg.serverBase);
    const wan = this.cfg.wanBase ? this.normalizeBase(this.cfg.wanBase) : '';
    const check = async (base: string, kind: 'lan' | 'wan'): Promise<{ base: string; kind: 'lan' | 'wan' }> => {
      const healthUrl = `${base}/api/v1/health`;
      if (isTauriRuntime() && healthUrl.startsWith('http://')) {
        const res = await desktopBridge.httpRequest({
          url: healthUrl,
          method: 'GET',
          headers: {},
          timeout_ms: 1500,
        });
        if (!res || !res.ok) throw new Error(res?.error || `HTTP ${res?.status ?? 0}`);
        return { base, kind };
      }
      const ctrl = new AbortController();
      const t = window.setTimeout(() => ctrl.abort(), 1800);
      try {
        const r = await fetch(healthUrl, { signal: ctrl.signal });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return { base, kind };
      } finally {
        window.clearTimeout(t);
      }
    };

    // 尝试探测已保存的 LAN（和可选 WAN）
    if (!wan || wan === lan) {
      try {
        await check(lan, 'lan');
        this.activeBase = lan;
        this.activeRoute = lan === '.' ? 'same-origin' : 'lan';
        return lan;
      } catch {
        // LAN 直连失败且记住过 server_id：后台 1 秒按同一 server_id 找回新 IP 无感续连
        if (this.cfg.serverId && isTauriRuntime()) {
          const peers = await this.discoverLanServers(false);
          const matched = peers.find((p) => p.server_id === this.cfg.serverId);
          if (matched && matched.url && this.normalizeBase(matched.url) !== lan) {
            this.setConfig({ serverBase: matched.url, serverId: matched.server_id }, true);
            this.activeBase = this.normalizeBase(matched.url);
            this.activeRoute = 'lan';
            return this.activeBase;
          }
        }
        this.activeBase = lan;
        this.activeRoute = 'lan';
        return lan;
      }
    }
    try {
      // 优先给 LAN 150ms 先发优势，失败则秒切 WAN
      const winner = await Promise.any([
        check(lan, 'lan'),
        new Promise<{ base: string; kind: 'lan' | 'wan' }>((resolve, reject) => {
          window.setTimeout(() => {
            check(wan, 'wan').then(resolve, reject);
          }, 150);
        }),
      ]);
      this.activeBase = winner.base;
      this.activeRoute = winner.kind;
      this.notify();
      return winner.base;
    } catch {
      // 双线均不通且桌面端记住过 server_id 时，尝试局域网自愈（绝不覆写 wanBase）
      if (this.cfg.serverId && isTauriRuntime()) {
        const peers = await this.discoverLanServers(false);
        const matched = peers.find((p) => p.server_id === this.cfg.serverId);
        if (matched && matched.url) {
          this.setConfig({ serverBase: matched.url, serverId: matched.server_id }, true);
          this.activeBase = this.normalizeBase(matched.url);
          this.activeRoute = 'lan';
          return this.activeBase;
        }
      }
      this.activeBase = lan;
      this.activeRoute = 'lan';
      return lan;
    }
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private notify(): void {
    this.listeners.forEach((fn) => fn());
  }

  getConfig(): TransportConfig {
    return { ...this.cfg };
  }

  getRuntimeMeta() {
    return {
      playbackSource: this.playbackSource,
      isTauri: isTauriRuntime(),
      activeBase: this.activeBase,
      activeRoute: this.activeRoute,
    };
  }

  setCsrfToken(csrf: string): void {
    this.cfg = { ...this.cfg, csrfToken: csrf || '' };
  }

  applyClientConfig(cfg: ClientConfig): void {
    if (cfg.playback_source) this.playbackSource = cfg.playback_source;
  }

  setConfig(patch: Partial<TransportConfig>, rediscovered = false): void {
    const nextServerBase = patch.serverBase ?? patch.userBase ?? this.cfg.serverBase;
    const sameKnownServer = rediscovered && !!this.cfg.serverId && this.cfg.serverId === patch.serverId;
    const changedServer = this.normalizeBase(nextServerBase) !== this.normalizeBase(this.cfg.serverBase)
      && !sameKnownServer;
    const changedIdentity = !!this.cfg.serverId && !!patch.serverId && this.cfg.serverId !== patch.serverId;
    if (changedServer || changedIdentity) this.measureQueue.length = 0;
    if (isTauriRuntime() && (changedServer || changedIdentity)) {
      // A manually selected server must never receive another server's token.
      void this.clearSession();
    }
    this.cfg = {
      ...this.cfg,
      ...patch,
      serverBase: nextServerBase,
      userBase: nextServerBase,
    };
    this.activeBase = this.cfg.mode === 'proxy' ? '.' : this.normalizeBase(this.cfg.serverBase);
    this.activeRoute = this.activeBase === '.' ? 'same-origin' : 'lan';
    try {
      // 安全红线 §4.2：严禁把 Bearer Token 或 CSRF 写入 localStorage
      const safeMeta = {
        mode: this.cfg.mode,
        serverBase: this.cfg.serverBase,
        wanBase: this.cfg.wanBase,
        serverId: this.cfg.serverId || '',
        rememberSession: this.cfg.rememberSession,
      };
      localStorage.setItem(CFG_KEY, JSON.stringify(safeMeta));
    } catch {
      // ignore
    }
    if (isTauriRuntime() && typeof patch.token === 'string') {
      const token = patch.token.trim();
      const generation = this.sessionGeneration;
      this.keyringOp = this.keyringOp.then(async () => {
        if (token) {
          const saved = await desktopBridge.writeKeyringToken(KEYRING_SERVICE, KEYRING_ACCOUNT_TOKEN, token);
          if (saved && generation === this.sessionGeneration) {
            try { localStorage.removeItem(KEYRING_REVOKED_KEY); } catch { /* keep the session in memory */ }
          }
        }
        else await desktopBridge.deleteKeyringToken(KEYRING_SERVICE, KEYRING_ACCOUNT_TOKEN);
      });
    }
    this.notify();
  }

  async clearSession(): Promise<void> {
    this.sessionGeneration += 1;
    this.cfg = { ...this.cfg, token: '', csrfToken: '' };
    if (isTauriRuntime()) {
      try { localStorage.setItem(KEYRING_REVOKED_KEY, '1'); } catch { /* do not restore from inaccessible storage */ }
      this.keyringOp = this.keyringOp.then(async () => {
        await desktopBridge.deleteKeyringToken(KEYRING_SERVICE, KEYRING_ACCOUNT_TOKEN);
      });
      await this.keyringOp;
    }
    this.notify();
  }

  isDemoMode(): boolean {
    return this.cfg.mode === 'demo';
  }

  private normalizeBase(base: string): string {
    if (!base || base === '.' || base === './') return '.';
    return base.replace(/\/+$/, '');
  }

  buildApiUrl(path: string): string {
    const clean = path.startsWith('/') ? path : `/${path}`;
    const base = this.cfg.mode === 'proxy' ? '.' : this.activeBase;
    return base === '.' ? `.${clean}` : `${base}${clean}`;
  }

  /**
   * 统一解析服务端返回的图片/缩略图/剧照/视频签名 URL
   * 安全红线：严禁拼接 ?token=；服务端已输出短期 HMAC 签名 (?exp=&sig=)
   * 桌面端对 http:// 图片资源自动走原生 avera-media:// 协议，彻底免疫 WebView2 本地网络拦截
   */
  resolveMediaUrl(raw?: string): string {
    if (!raw) return '';
    let resolved = raw;
    if (
      raw.startsWith('data:') ||
      raw.startsWith('blob:') ||
      raw.startsWith('http://') ||
      raw.startsWith('https://')
    ) {
      resolved = raw;
    } else {
      const base = this.cfg.mode === 'proxy' ? '.' : this.activeBase;
      if (raw.startsWith('./')) {
        resolved = base === '.' ? raw : `${base}${raw.slice(1)}`;
      } else if (raw.startsWith('/')) {
        resolved = base === '.' ? `.${raw}` : `${base}${raw}`;
      }
    }
    if (
      isTauriRuntime() &&
      resolved.startsWith('http://') &&
      !resolved.startsWith('http://avera-media.localhost/') &&
      !resolved.startsWith('http://tauri.localhost/') &&
      !resolved.includes('/play/')
    ) {
      return `http://avera-media.localhost/p?url=${encodeURIComponent(resolved)}`;
    }
    return resolved;
  }

  resolveAbsoluteUrl(raw?: string): string {
    if (!raw) return '';
    if (raw.startsWith('http://') || raw.startsWith('https://')) return raw;
    const base = this.cfg.mode === 'proxy' ? '.' : this.activeBase;
    let rel = raw;
    if (raw.startsWith('./')) {
      rel = base === '.' ? raw : `${base}${raw.slice(1)}`;
    } else if (raw.startsWith('/')) {
      rel = base === '.' ? `.${raw}` : `${base}${raw}`;
    }
    if (rel.startsWith('http://') || rel.startsWith('https://')) return rel;
    if (typeof window !== 'undefined') {
      return new URL(rel, window.location.href).toString();
    }
    return rel;
  }

  /** 兼容旧调用签名；优先使用服务端下发的签名 play_direct / play_remux */
  resolvePlayUrl(metadataIdOrSigned: number | string, fileKey = ''): string {
    if (typeof metadataIdOrSigned === 'string' && metadataIdOrSigned.includes('/api/')) {
      return this.resolveMediaUrl(metadataIdOrSigned);
    }
    const src = encodeURIComponent(this.playbackSource || 'local');
    let path = `/api/user/play/${src}/${metadataIdOrSigned}`;
    if (fileKey) path += `?key=${encodeURIComponent(fileKey)}`;
    return this.buildApiUrl(path);
  }

  resolveAbsolutePlayUrl(metadataIdOrSigned: number | string, fileKey = ''): string {
    const rel = this.resolvePlayUrl(metadataIdOrSigned, fileKey);
    return this.resolveAbsoluteUrl(rel);
  }

  resolveUpstreamWebUrl(): string {
    return this.activeBase === '.' ? './' : this.activeBase;
  }

  async request<T>(
    path: string,
    options: RequestInit & { timeoutMs?: number; skipCsrf?: boolean; skipAuth?: boolean } = {},
  ): Promise<T> {
    const { timeoutMs = 25000, headers: extraHeaders, skipCsrf, skipAuth, ...rest } = options;
    const url = this.buildApiUrl(path);
    const method = (rest.method || 'GET').toUpperCase();
    const startedAt = typeof performance !== 'undefined' ? performance.now() : Date.now();
    const elapsedMs = () => (typeof performance !== 'undefined' ? performance.now() : Date.now()) - startedAt;
    const headers = new Headers(extraHeaders);
    const isFormData = typeof FormData !== 'undefined' && rest.body instanceof FormData;
    if (!isFormData && !headers.has('Content-Type') && rest.body && typeof rest.body === 'string') {
      headers.set('Content-Type', 'application/json');
    }
    // Desktop / Bearer 模式带 Authorization 头；Web 模式走 HttpOnly Cookie + X-AVera-CSRF
    if (!skipAuth && this.cfg.token) {
      headers.set('Authorization', `Bearer ${this.cfg.token}`);
    }
    if (!skipCsrf && this.cfg.csrfToken && method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS') {
      headers.set('X-AVera-CSRF', this.cfg.csrfToken);
    }

    // Desktop 原生直连 http:// 走 Rust socket 通道（彻底免疫 WebView2 LNA/PNA/CORS 与代理劫持）
    if (isTauriRuntime() && !isFormData && url.startsWith('http://')) {
      const hdrMap: Record<string, string> = {};
      headers.forEach((v, k) => {
        hdrMap[k] = v;
      });
      const nativeRes = await desktopBridge.httpRequest({
        url,
        method,
        headers: hdrMap,
        body: typeof rest.body === 'string' ? rest.body : undefined,
        timeout_ms: timeoutMs,
      });
      if (nativeRes) {
        const dur = elapsedMs();
        if (nativeRes.error || nativeRes.status === 0) {
          const msg = nativeRes.error || '无法连接到 AVera 服务器';
          recordApiDiagnostic({ method, path, status: 0, durationMs: dur, summary: msg });
          throw new TransportError(0, msg);
        }
        if (!nativeRes.ok) {
          let msg = `HTTP ${nativeRes.status}`;
          const retryRaw = nativeRes.headers['retry-after'];
          const retryAfter = retryRaw ? Number(retryRaw) : undefined;
          if (nativeRes.body) {
            try {
              const j = JSON.parse(nativeRes.body) as { detail?: string; error?: string; message?: string };
              msg = j.detail || j.error || j.message || nativeRes.body.slice(0, 240);
            } catch {
              msg = nativeRes.body.slice(0, 240);
            }
          }
          recordApiDiagnostic({ method, path, status: nativeRes.status, durationMs: dur, summary: msg });
          throw new TransportError(nativeRes.status, msg, retryAfter);
        }
        if (dur > 4500) {
          recordApiDiagnostic({ method, path, status: nativeRes.status, durationMs: dur, summary: `慢响应 (${Math.round(dur)}ms)` });
        }
        const txt = nativeRes.body || '';
        if (!txt) return {} as T;
        try {
          return JSON.parse(txt) as T;
        } catch {
          return txt as unknown as T;
        }
      }
    }

    let measureStart = -1;
    if (
      (method === 'GET' || (method === 'POST' && path === '/api/v1/gallery/browse')) && !isTauriRuntime()
      && typeof window !== 'undefined' && typeof performance !== 'undefined'
      && window.location.search.includes('averaMeasure=1') && /^https?:$/.test(window.location.protocol)
      && !('__TAURI__' in window || '__TAURI_INTERNALS__' in window || 'electronAPI' in window || /electron/i.test(window.navigator?.userAgent || ''))
    ) {
      try {
        if (new URLSearchParams(window.location.search).get('averaMeasure') === '1' && new URL(url, window.location.href).origin === window.location.origin) {
          // Chromium's default resource buffer fills after a few image walls.
          // Keep the higher limit local to this opt-in review document.
          if (!this.measuringResources) {
            performance.setResourceTimingBufferSize?.(4096);
            this.measuringResources = true;
          }
          const prev = this.measureQueue.splice(0, 8);
          const parts = prev.map(s => s.split('|'));
          headers.set('X-AVera-Measure', parts.length ? `1;${parts.map(([s]) => s).join(';')}` : '1');
          const phases = parts.map(([, p]) => p).filter(Boolean);
          if (phases.length) headers.set('X-AVera-Phases', phases.join(';'));
          measureStart = performance.now();
        }
      } catch { /* ignore */ }
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    const abort = () => controller.abort();
    if (rest.signal?.aborted) abort();
    else rest.signal?.addEventListener('abort', abort, { once: true });
    try {
      const resp = await fetch(url, {
        priority: 'high' as const,
        ...rest,
        method,
        headers,
        credentials: this.cfg.mode === 'proxy' ? 'same-origin' : 'include',
        signal: controller.signal,
      } as RequestInit);
      if (!resp.ok) {
        let msg = `HTTP ${resp.status}`;
        const retryHeader = resp.headers.get('Retry-After');
        const retryAfter = retryHeader ? Number(retryHeader) : undefined;
        try {
          const text = await resp.text();
          if (text) {
            try {
              const j = JSON.parse(text) as { detail?: string; error?: string; message?: string };
              msg = j.detail || j.error || j.message || text;
            } catch {
              msg = text.slice(0, 240);
            }
          }
        } catch {
          // ignore
        }
        recordApiDiagnostic({ method, path, status: resp.status, durationMs: elapsedMs(), summary: msg });
        throw new TransportError(resp.status, msg, retryAfter);
      }
      const okDur = elapsedMs();
      if (okDur > 4500) {
        recordApiDiagnostic({ method, path, status: resp.status, durationMs: okDur, summary: `慢响应 (${Math.round(okDur)}ms)` });
      }
      const ct = resp.headers.get('content-type') || '';
      if (ct.includes('application/json')) {
        const data = (await resp.json()) as T;
        if (measureStart >= 0) {
          try {
            const sample = resp.headers.get('x-avera-sample')?.trim() || '';
            if (/^\d{13}$/.test(sample) && resp.url && typeof performance.getEntriesByName === 'function') {
              const entries = performance.getEntriesByName(resp.url, 'resource') as PerformanceResourceTiming[];
              for (let i = entries.length - 1; i >= 0; i -= 1) {
                const e = entries[i];
                if (e && e.requestStart > 0 && e.responseStart > 0 && e.responseEnd > 0 && e.fetchStart >= measureStart && (!e.initiatorType || e.initiatorType === 'fetch')) {
                  const clamp = (v: number) => Math.min(99999, Math.max(0, Math.round(Number.isFinite(v) ? v : 0)));
                  if (this.measureQueue.length >= 8) this.measureQueue.shift();
                  const base = [sample, ...[e.requestStart - e.fetchStart, e.responseStart - e.requestStart,
                    e.responseEnd - e.responseStart, performance.now() - e.responseEnd].map(clamp)].join(',');
                  let phases = '';
                  if (typeof performance.getEntriesByType === 'function' && e.requestStart > 0) {
                    // Only completed resources can be counted. Keep counters, never URLs.
                    let images = 0, active = 0, other = 0, chunkWait = 0;
                    for (const r of performance.getEntriesByType('resource') as PerformanceResourceTiming[]) {
                      if (r.responseEnd < e.fetchStart - 1500 || r.requestStart >= e.requestStart ||
                        r.requestStart <= 0 || !r.name.startsWith(window.location.origin + '/')) continue;
                      if (r.initiatorType === 'script') chunkWait = Math.max(chunkWait, r.requestStart - r.fetchStart);
                      if (r.responseEnd <= e.fetchStart) continue;
                      if (r.initiatorType === 'img') images++;
                      else other++;
                      if (r.requestStart <= e.fetchStart) active++;
                    }
                    const protocol = ({ 'http/1.1': 1, h2: 2, h3: 3 } as Record<string, number>)[e.nextHopProtocol] ?? 0;
                    phases = '|' + [sample, ...[e.domainLookupStart - e.fetchStart, e.domainLookupEnd - e.domainLookupStart,
                      e.connectStart - e.domainLookupEnd, e.connectEnd - e.connectStart, e.requestStart - e.connectEnd,
                      images, active, other, chunkWait, Number(window.document?.hidden ?? false), protocol].map(clamp)].join(',');
                  }
                  this.measureQueue.push(base + phases);
                  break;
                }
              }
            }
          } catch { /* ignore */ }
        }
        return data;
      }
      const txt = await resp.text();
      if (!txt) return {} as T;
      try {
        return JSON.parse(txt) as T;
      } catch {
        return txt as unknown as T;
      }
    } catch (err) {
      if (err instanceof TransportError) throw err;
      if (err instanceof DOMException && err.name === 'AbortError') {
        if (rest.signal?.aborted) {
          throw err;
        }
        recordApiDiagnostic({ method, path, status: 408, durationMs: elapsedMs(), summary: '请求超时' });
        throw new TransportError(408, '请求超时，请检查 AVera 服务连接');
      }
      const msg = err instanceof Error ? err.message : '无法连接到 AVera 服务';
      recordApiDiagnostic({ method, path, status: 0, durationMs: elapsedMs(), summary: msg });
      throw new TransportError(0, msg);
    } finally {
      rest.signal?.removeEventListener('abort', abort);
      window.clearTimeout(timer);
    }
  }

  async checkAuthStatus(): Promise<{ setup_required: boolean }> {
    return this.request<{ setup_required: boolean }>('/api/v1/auth/status', { timeoutMs: 5000 });
  }

  async setupAdmin(username: string, password: string): Promise<{ ok: boolean }> {
    return this.request<{ ok: boolean }>('/api/v1/auth/setup', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
      skipCsrf: true,
      skipAuth: true,
      timeoutMs: 8000,
    });
  }

  async login(
    username: string,
    password: string,
  ): Promise<{
    ok: boolean;
    user: AuthUser;
    csrf_token: string;
    bearer_token?: string;
    evicted_sessions?: number;
    session_notice?: string;
  }> {
    const isDesktop = isTauriRuntime();
    const res = await this.request<{
      ok: boolean;
      user: AuthUser;
      csrf_token: string;
      bearer_token?: string;
      evicted_sessions?: number;
      session_notice?: string;
    }>('/api/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify({
        username,
        password,
        device_name: isDesktop ? 'AVera Desktop (Tauri 2)' : 'AVera Web Browser',
        device_type: isDesktop ? 'desktop' : 'web',
      }),
      skipCsrf: true,
      skipAuth: true,
      timeoutMs: 8000,
    });
    if (res.csrf_token) this.setCsrfToken(res.csrf_token);
    if (isDesktop && res.bearer_token) {
      this.setConfig({ token: res.bearer_token });
    }
    return res;
  }

  async fetchMe(): Promise<AuthUser> {
    const me = await this.request<AuthUser>('/api/v1/auth/me', { timeoutMs: 6000 });
    if (me.csrf_token) this.setCsrfToken(me.csrf_token);
    return me;
  }

  async logout(): Promise<boolean> {
    try {
      await this.request('/api/v1/auth/logout', {
        method: 'POST', body: '{}', timeoutMs: 8000, keepalive: !isTauriRuntime(),
      });
      return true;
    } catch (error) {
      return error instanceof TransportError && error.status === 401;
    } finally {
      await this.clearSession();
    }
  }

  async createQrLogin(deviceName?: string): Promise<{ ok: boolean; code: string; expires_in: number; qr_payload?: string }> {
    return this.request('/api/v1/auth/qr/create', {
      method: 'POST',
      body: JSON.stringify({
        device_name: deviceName || (isTauriRuntime() ? 'AVera Desktop' : 'AVera Web'),
      }),
      skipCsrf: true,
    });
  }

  async pollQrLogin(code: string): Promise<{
    ok: boolean;
    status: 'pending' | 'approved' | 'expired' | string;
    bearer_token?: string;
    token?: string;
    user?: AuthUser;
  }> {
    return this.request(`/api/v1/auth/qr/poll?code=${encodeURIComponent(code)}`, { timeoutMs: 6000 });
  }

  async approveQrLogin(code: string): Promise<{ ok: boolean }> {
    return this.request('/api/v1/auth/qr/approve', {
      method: 'POST',
      body: JSON.stringify({ code }),
    });
  }

  async fetchCapabilities(): Promise<ServerCapabilities> {
    if (this.isDemoMode()) {
      return {
        version: '1.0.1-preview',
        setup_required: false,
        extensions: [
          'actors', 'collections', 'facets', 'highlights', 'plot_chapters',
          'radar', 'ratings', 'stills', 'subtitles', 'vision', 'watch_later',
        ],
        role: 'admin',
        supportsCookieAuth: true,
        supportsSignedMedia: true,
        supportsRemux: true,
        trailersEnabled: false,
        features: {
          trailers: { enabled: false },
          dual_db: true,
          web_remux: true,
          caretaker_sla_watchdog: true,
          subscription_pool: true,
          mcp_server: true,
          ai_experience: true,
        },
        plugins: { slots: [], loaded_count: 0, total_count: 0, actions: [] },
      };
    }
    const raw = await this.request<{
      version: string;
      setup_required?: boolean;
      features?: Record<string, unknown> & { trailers?: { enabled?: boolean } };
      plugins?: ServerCapabilities['plugins'];
      storage?: ServerCapabilities['storage'];
    }>('/api/v1/capabilities', { timeoutMs: 6000 });

    return {
      version: raw.version || '1.0.1',
      setup_required: Boolean(raw.setup_required),
      extensions: [
        'actors', 'collections', 'facets', 'highlights', 'plot_chapters',
        'radar', 'ratings', 'stills', 'subtitles', 'vision', 'watch_later',
      ],
      role: 'admin',
      supportsCookieAuth: true,
      supportsSignedMedia: true,
      supportsRemux: Boolean(raw.features?.web_remux ?? true),
      trailersEnabled: Boolean(raw.features?.trailers?.enabled),
      features: raw.features,
      plugins: raw.plugins,
      storage: raw.storage,
    };
  }
}

export const transport = new TransportAdapterImpl();
