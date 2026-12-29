export interface ClientApiDiagnostic {
  time: string;
  kind: 'api_error' | 'api_slow';
  method: string;
  path: string;
  status: number;
  duration_ms: number;
  summary: string;
}

export interface ClientRuntimeDiagnostic {
  time: string;
  kind: 'runtime_error' | 'unhandled_rejection';
  message: string;
  source?: string;
}

export interface RouteTrailEntry {
  time: string;
  path: string;
  label: string;
}

export interface ClientDiagnosticItem extends Record<string, unknown> {
  time: string;
  kind: 'api_error' | 'api_slow' | 'runtime_error' | 'unhandled_rejection';
  summary: string;
  method?: string;
  path?: string;
  status?: number;
  duration_ms?: number;
  source?: string;
}

const MAX_API_ISSUES = 25;
const MAX_RUNTIME_ERRORS = 15;
const MAX_ROUTE_TRAIL = 10;

const SECRET_INLINE_RE =
  /(?:(?:bearer|basic)\s+[a-z0-9._~+/=-]+|(?:password|passwd|token|access[_-]?token|refresh[_-]?token|secret|set-cookie|cookie|api[_-]?key|authorization|sig|signature)\s*[:=]\s*[^\s,;'"&]+)/gi;
const URL_CRED_RE = /\b(https?|ftp|socks5?):\/\/[^/\s:@]+:[^/\s@]+@/gi;
const SENSITIVE_QS_RE =
  /([?&])(?:sig|signature|exp|expires|token|access_token|refresh_token|auth|authorization|password|passwd|secret|cookie|api_key|apikey)=[^&\s#]+/gi;
const RAW_LINK_RE = /(?:magnet:\?|ed2k:\/\/|thunder:\/\/|urn:btih:)\S*/gi;
const IPV4_RE = /\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?::\d{1,5})?\b/g;

const apiIssues: ClientApiDiagnostic[] = [];
const runtimeErrors: ClientRuntimeDiagnostic[] = [];
const routeTrail: RouteTrailEntry[] = [];
let discardedErrorCount = 0;
let globalListenersInstalled = false;

function redactSensitiveTokens(text: string): string {
  return text
    .replace(URL_CRED_RE, '$1://[已脱敏凭据]@')
    .replace(RAW_LINK_RE, '[已脱敏链接]')
    .replace(SENSITIVE_QS_RE, '$1[已脱敏参数]')
    .replace(SECRET_INLINE_RE, '[已脱敏]')
    .replace(IPV4_RE, '[已脱敏IP]');
}

export function sanitizeDiagnosticText(raw: unknown, maxLen = 220): string {
  const cleaned = redactSensitiveTokens(String(raw ?? ''))
    .replace(/\s+/g, ' ')
    .trim();
  if (cleaned.length <= maxLen) return cleaned;
  return `${cleaned.slice(0, maxLen - 1)}…`;
}

export function sanitizeMultilineDiagnosticText(raw: unknown, maxLen = 8000): string {
  const normalized = String(raw ?? '').replace(/\r\n?/g, '\n');
  const cleaned = normalized
    .split('\n')
    .map((line) => redactSensitiveTokens(line).replace(/[ \t]+/g, ' ').trimEnd())
    .join('\n')
    .trim();
  if (cleaned.length <= maxLen) return cleaned;
  return `${cleaned.slice(0, maxLen - 1)}…`;
}

export function sanitizeDiagnosticPath(rawPath: string): string {
  const input = String(rawPath || '').trim();
  if (!input) return '/';
  try {
    const base = 'http://avera.local';
    const parsed = new URL(input.startsWith('http') ? input : input.startsWith('/') ? input : `/${input}`, base);
    return parsed.pathname;
  } catch {
    const noQuery = input.split('?')[0] || '/';
    return sanitizeDiagnosticText(noQuery, 120);
  }
}

export function resolveRouteLabel(rawPath: string): string {
  const clean = (rawPath || '/').split('?')[0].replace(/\/+$/, '') || '/';
  const qs = rawPath.includes('?') ? new URLSearchParams(rawPath.slice(rawPath.indexOf('?') + 1)) : null;

  if (clean === '/') return '首页';
  if (clean.startsWith('/library/picks')) return '订阅雷达 · 待挑片单';
  if (clean.startsWith('/library/dramas') || clean.startsWith('/dramas')) return '短剧';
  if (clean.startsWith('/library/source-review')) return '片源核对';
  if (clean.startsWith('/library')) return '片库';
  if (clean.startsWith('/influencers')) return '国产/网黄';
  if (clean.startsWith('/downloads')) return '下载中心';
  if (clean.startsWith('/radar')) return '订阅雷达';
  if (clean.startsWith('/discover')) {
    const tab = (qs?.get('tab') || '').toLowerCase();
    if (tab === 'gallery' || tab === 'visual') return '视觉画廊';
    if (tab === 'plot' || tab === 'analyzed') return '故事书架';
    return '发现';
  }
  if (clean.startsWith('/shorts')) return '刷一刷';
  if (clean.startsWith('/actors/')) return '演员详情';
  if (clean.startsWith('/actors')) return '演员墙';
  if (clean.startsWith('/item/')) return '影片详情';
  if (clean.startsWith('/play/')) return '播放器';
  if (clean.startsWith('/story/')) return '视觉小说';
  if (clean.startsWith('/facets')) return '分类浏览';
  if (clean.startsWith('/advanced-filter')) return '高级筛选';
  if (clean.startsWith('/mine')) return '我的';
  if (clean.startsWith('/preferences')) return '个人偏好';
  if (clean.startsWith('/admin')) return '管理与设置';
  if (clean.startsWith('/feedback')) return '问题反馈';
  return clean;
}

export function suggestCategoryForRoute(rawPath: string): string {
  const clean = (rawPath || '/').split('?')[0];
  if (clean.startsWith('/downloads') || clean.startsWith('/influencers') || clean.startsWith('/dramas')) {
    return '下载与路径';
  }
  if (clean.startsWith('/play/') || clean.startsWith('/shorts') || clean.startsWith('/story/')) {
    return '播放与字幕';
  }
  if (clean.startsWith('/radar') || clean.startsWith('/library/picks')) {
    return '订阅与核对';
  }
  if (clean.startsWith('/discover') || clean === '/') {
    return '推荐与画廊';
  }
  if (clean.startsWith('/actors') || clean.startsWith('/item/') || clean.startsWith('/library')) {
    return '资料与演员';
  }
  return '卡顿与报错';
}

export function recordApiDiagnostic(entry: {
  method: string;
  path: string;
  status: number;
  durationMs: number;
  summary: string;
}): void {
  const safePath = sanitizeDiagnosticPath(entry.path);
  // 忽略反馈页自身请求，避免自循环噪音
  if (safePath.startsWith('/api/v1/feedback')) return;
  const isError = entry.status === 0 || entry.status >= 400;
  const isSlow = !isError && entry.durationMs > 4500;
  if (!isError && !isSlow) return;

  apiIssues.unshift({
    time: new Date().toISOString(),
    kind: isError ? 'api_error' : 'api_slow',
    method: (entry.method || 'GET').toUpperCase(),
    path: safePath,
    status: entry.status,
    duration_ms: Math.max(0, Math.round(entry.durationMs)),
    summary: sanitizeDiagnosticText(entry.summary || (isSlow ? `响应较慢 (${Math.round(entry.durationMs)}ms)` : `HTTP ${entry.status}`)),
  });
  if (apiIssues.length > MAX_API_ISSUES) {
    discardedErrorCount += apiIssues.length - MAX_API_ISSUES;
    apiIssues.length = MAX_API_ISSUES;
  }
}

export function recordRuntimeDiagnostic(
  kind: 'runtime_error' | 'unhandled_rejection',
  message: string,
  source?: string,
): void {
  const cleanMsg = sanitizeDiagnosticText(message, 240);
  if (!cleanMsg) return;
  runtimeErrors.unshift({
    time: new Date().toISOString(),
    kind,
    message: cleanMsg,
    source: source ? sanitizeDiagnosticPath(source) : undefined,
  });
  if (runtimeErrors.length > MAX_RUNTIME_ERRORS) {
    discardedErrorCount += runtimeErrors.length - MAX_RUNTIME_ERRORS;
    runtimeErrors.length = MAX_RUNTIME_ERRORS;
  }
}

export function recordRouteVisit(fullPath: string): void {
  const safePath = sanitizeDiagnosticPath(fullPath);
  if (routeTrail[0]?.path === safePath) return;
  routeTrail.unshift({
    time: new Date().toISOString(),
    path: safePath,
    label: resolveRouteLabel(safePath),
  });
  if (routeTrail.length > MAX_ROUTE_TRAIL) {
    routeTrail.length = MAX_ROUTE_TRAIL;
  }
}

export function installGlobalErrorCapture(): void {
  if (globalListenersInstalled || typeof window === 'undefined') return;
  globalListenersInstalled = true;

  window.addEventListener('error', (ev) => {
    const msg = ev.error instanceof Error ? `${ev.error.name}: ${ev.error.message}` : ev.message || '前端脚本运行错误';
    const src = ev.filename ? `${ev.filename}${ev.lineno ? `:${ev.lineno}` : ''}` : undefined;
    recordRuntimeDiagnostic('runtime_error', msg, src);
  });

  window.addEventListener('unhandledrejection', (ev) => {
    const reason = ev.reason;
    if (reason instanceof DOMException && reason.name === 'AbortError') return;
    const msg =
      reason instanceof Error
        ? `${reason.name}: ${reason.message}`
        : typeof reason === 'string'
          ? reason
          : '未处理的异步异常';
    recordRuntimeDiagnostic('unhandled_rejection', msg);
  });
}

export function clearClientDiagnostics(): void {
  apiIssues.length = 0;
  runtimeErrors.length = 0;
  routeTrail.length = 0;
  discardedErrorCount = 0;
}

export function getClientDiagnostics(): {
  apiIssues: ClientApiDiagnostic[];
  runtimeErrors: ClientRuntimeDiagnostic[];
  routeTrail: RouteTrailEntry[];
  clientErrors: ClientDiagnosticItem[];
  omittedErrorCount: number;
} {
  const combined: ClientDiagnosticItem[] = [
    ...apiIssues.map((it) => ({
      time: it.time,
      kind: it.kind,
      method: it.method,
      path: it.path,
      status: it.status,
      duration_ms: it.duration_ms,
      summary: it.summary,
    })),
    ...runtimeErrors.map((it) => ({
      time: it.time,
      kind: it.kind,
      summary: it.message,
      ...(it.source ? { source: it.source } : {}),
    })),
  ].sort((a, b) => b.time.localeCompare(a.time));

  return {
    apiIssues: [...apiIssues],
    runtimeErrors: [...runtimeErrors],
    routeTrail: [...routeTrail],
    clientErrors: combined.slice(0, 20),
    omittedErrorCount: discardedErrorCount + Math.max(0, combined.length - 20),
  };
}
