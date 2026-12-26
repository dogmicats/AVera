import type { CSSProperties, FormEvent } from 'react';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { transport } from '@/adapters/transport';

export type ExploreSearchLang = 'all' | 'zh' | 'ja' | 'en';
type LocalLangFilter = ExploreSearchLang | 'other';

export interface ExploreProvider {
  id: string;
  name: string;
  state: string;
  message?: string;
  retry_after?: number;
  counts?: Record<string, number>;
}

export interface ExploreItemDetail {
  cues?: number;
  dialogue?: number;
  shown?: number;
  first?: number;
  last?: number;
  encoding?: string;
}

export interface ExploreItem {
  id: string;
  name: string;
  provider: string;
  lang: string;
  lang_tag: string;
  score: number;
  score_kind: string;
  reasons: string[];
  state: string;
  message?: string;
  wait_seconds?: number;
  detail?: ExploreItemDetail;
}

export interface ExploreSession {
  id: string;
  q: string;
  lab: boolean;
  running: boolean;
  providers: ExploreProvider[];
  items: ExploreItem[];
  hint?: string;
}

export interface SubtitleFinderProps {
  itemId?: number;
  canonicalKey?: string;
  initialQuery: string;
  lab?: boolean;
  autoSearch?: boolean;
  resumeId?: string;
  onStarted?: (id: string) => void;
  onSaved?: () => void;
  onCaptcha?: (provider: string) => void;
  renderProviderInline?: (providerId: string) => React.ReactNode;
  captchaRevision?: number;
}

type Tone = 'neutral' | 'active' | 'ok' | 'warn' | 'danger';

interface ProviderCooldownEntry {
  untilMs: number;
  serverRetryAfter: number;
}

interface ProviderLimitInfo {
  isLimited: boolean;
  isLocked: boolean;
  remainingSec: number | null;
  cooldownElapsed: boolean;
}

const REQUEST_TIMEOUT_MS = 15000;
const POLL_INTERVAL_MS = 1500;

const SEARCH_LANG_OPTIONS: ReadonlyArray<{ value: ExploreSearchLang; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'zh', label: '中文' },
  { value: 'ja', label: '日语' },
  { value: 'en', label: '英语' },
];

const ACTIVE_CHECK_STATES = new Set(['checking', 'waiting', 'downloading']);
const ACTIVE_PROVIDER_STATES = new Set(['waiting', 'searching']);
const NON_RETRYABLE_PROVIDER_STATES = new Set(['waiting', 'searching', 'disabled', 'unsupported', 'ready']);

const PROVIDER_STATE_META: Record<string, { label: string; tone: Tone }> = {
  waiting: { label: '排队中', tone: 'neutral' },
  searching: { label: '检索中', tone: 'active' },
  ready: { label: '已返回', tone: 'ok' },
  empty: { label: '暂无匹配', tone: 'neutral' },
  disabled: { label: '未启用', tone: 'neutral' },
  unsupported: { label: '不支持', tone: 'neutral' },
  captcha: { label: '需验证', tone: 'warn' },
  limited: { label: '请稍后重试', tone: 'warn' },
  timeout: { label: '请求超时', tone: 'danger' },
  changed: { label: '站点页面有变化', tone: 'warn' },
  error: { label: '查询异常', tone: 'danger' },
};

const ITEM_STATE_META: Record<string, { label: string; tone: Tone }> = {
  found: { label: '可选用', tone: 'neutral' },
  checking: { label: '核验中', tone: 'active' },
  waiting: { label: '等待中', tone: 'warn' },
  downloading: { label: '获取正文中', tone: 'active' },
  verified: { label: '已核对', tone: 'ok' },
  failed: { label: '未能核对', tone: 'danger' },
  saving: { label: '保存中', tone: 'active' },
  saved: { label: '已保存', tone: 'ok' },
};

const LANG_TAG_LABELS: Record<string, string> = {
  chs: '简体中文',
  cht: '繁体中文',
  'chs&eng': '中英双语',
  jpn: '日语',
  eng: '英语',
  und: '未标明语言',
};

function sanitizeUserMessage(raw?: string): string {
  if (!raw) return '';
  const cleaned = raw
    .replace(/https?:\/\/\S+/gi, '')
    .replace(/\bwww\.\S+/gi, '')
    .replace(/\s+/g, ' ')
    .trim();
  return cleaned;
}

function formatClientError(err: unknown, fallback: string): string {
  if (err && typeof err === 'object') {
    const rec = err as { status?: unknown; message?: unknown; name?: unknown };
    const status = typeof rec.status === 'number' ? rec.status : undefined;
    if (status === 401 || status === 403) {
      return '登录状态已变更或无操作权限，请重新登录后再试。';
    }
    if (status === 404) {
      return '当前检索会话不存在或已过期，请重新搜索。';
    }
    if (status === 429) {
      return '请求过于频繁，请稍后再试。';
    }
    const rawMsg = typeof rec.message === 'string' ? rec.message : '';
    const lower = rawMsg.toLowerCase();
    if (rec.name === 'AbortError' || lower.includes('timeout') || lower.includes('timed out')) {
      return '请求超时，请稍后重试。';
    }
    if (lower.includes('401') || lower.includes('403') || lower.includes('unauthorized') || lower.includes('forbidden')) {
      return '登录状态已变更或无操作权限，请重新登录后再试。';
    }
    const sanitized = sanitizeUserMessage(rawMsg);
    if (sanitized && /[\u4e00-\u9fff]/.test(sanitized) && !sanitized.includes('Error:') && sanitized.length <= 140) {
      return sanitized;
    }
  }
  return fallback;
}

function normalizeSession(raw: ExploreSession): ExploreSession {
  const providers = Array.isArray(raw.providers)
    ? raw.providers.map((p) => ({
        id: String(p.id ?? ''),
        name: String(p.name ?? p.id ?? ''),
        state: String(p.state ?? 'waiting'),
        message: typeof p.message === 'string' ? p.message : undefined,
        retry_after:
          typeof p.retry_after === 'number' && Number.isFinite(p.retry_after) && p.retry_after >= 0
            ? p.retry_after
            : undefined,
        counts: p.counts && typeof p.counts === 'object' ? p.counts : undefined,
      }))
    : [];

  const items = Array.isArray(raw.items)
    ? raw.items.map((it) => ({
        id: String(it.id ?? ''),
        name: String(it.name ?? ''),
        provider: String(it.provider ?? ''),
        lang: typeof it.lang === 'string' ? it.lang : '',
        lang_tag: typeof it.lang_tag === 'string' ? it.lang_tag : 'und',
        score: typeof it.score === 'number' && Number.isFinite(it.score) ? it.score : 0,
        score_kind: typeof it.score_kind === 'string' ? it.score_kind : 'meta',
        reasons: Array.isArray(it.reasons) ? it.reasons.filter((r): r is string => typeof r === 'string' && r.trim().length > 0) : [],
        state: String(it.state ?? 'found'),
        message: typeof it.message === 'string' ? it.message : undefined,
        wait_seconds:
          typeof it.wait_seconds === 'number' && Number.isFinite(it.wait_seconds) ? it.wait_seconds : undefined,
        detail: it.detail && typeof it.detail === 'object' ? it.detail : undefined,
      }))
    : [];

  return {
    id: String(raw.id ?? ''),
    q: typeof raw.q === 'string' ? raw.q : '',
    lab: Boolean(raw.lab),
    running: Boolean(raw.running),
    providers,
    items,
    hint: typeof raw.hint === 'string' ? raw.hint : undefined,
  };
}

function getLangBuckets(langTag: string): Array<'zh' | 'ja' | 'en'> {
  const tag = langTag.toLowerCase();
  const buckets: Array<'zh' | 'ja' | 'en'> = [];
  if (tag.includes('chs') || tag.includes('cht') || tag === 'zh') {
    buckets.push('zh');
  }
  if (tag.includes('jpn') || tag === 'ja') {
    buckets.push('ja');
  }
  if (tag.includes('eng') || tag === 'en') {
    buckets.push('en');
  }
  return buckets;
}

function matchesLocalLang(langTag: string, filter: LocalLangFilter): boolean {
  if (filter === 'all') return true;
  const buckets = getLangBuckets(langTag);
  if (filter === 'other') return buckets.length === 0;
  return buckets.includes(filter);
}

function formatLangLabel(item: ExploreItem): string {
  const direct = item.lang.trim();
  if (direct) return direct;
  const mapped = LANG_TAG_LABELS[item.lang_tag.toLowerCase()];
  return mapped ?? '未标明语言';
}

function formatScore(score: number): string {
  if (!Number.isFinite(score)) return '0';
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

function formatScoreKindShort(kind: string): string {
  if (kind === 'full') return '正文评分';
  if (kind === 'meta') return '初评';
  return '评分';
}

function formatScoreKindDetail(kind: string): string {
  if (kind === 'full') return '已核对正文';
  if (kind === 'meta') return '按文件名和来源估算，尚未读正文';
  return '综合评分';
}

function formatTimestamp(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const mm = String(mins).padStart(2, '0');
  const ss = String(secs).padStart(2, '0');
  return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
}

function formatCooldownWait(seconds: number): string {
  const s = Math.max(1, Math.ceil(seconds));
  if (s < 60) {
    return `${s} 秒`;
  }
  const mins = Math.ceil(s / 60);
  if (mins < 60) {
    return `约 ${mins} 分钟`;
  }
  const hrs = Math.floor(mins / 60);
  const remMins = mins % 60;
  return remMins > 0 ? `约 ${hrs} 小时 ${remMins} 分钟` : `约 ${hrs} 小时`;
}

function reconcileProviderCooldowns(
  prev: Record<string, ProviderCooldownEntry>,
  providers: ExploreProvider[],
  nowMs: number,
  fromPoll: boolean
): Record<string, ProviderCooldownEntry> {
  const next: Record<string, ProviderCooldownEntry> = {};
  for (const p of providers) {
    if (p.state !== 'limited') continue;
    if (typeof p.retry_after !== 'number' || !Number.isFinite(p.retry_after) || p.retry_after <= 0) {
      continue;
    }
    const existing = prev[p.id];
    if (fromPoll && existing && existing.serverRetryAfter === p.retry_after) {
      next[p.id] = existing;
    } else {
      next[p.id] = {
        untilMs: nowMs + Math.ceil(p.retry_after) * 1000,
        serverRetryAfter: p.retry_after,
      };
    }
  }
  return next;
}

function getProviderLimitInfo(
  provider: ExploreProvider | undefined,
  cooldowns: Record<string, ProviderCooldownEntry>,
  nowMs: number
): ProviderLimitInfo {
  if (!provider || provider.state !== 'limited') {
    return { isLimited: false, isLocked: false, remainingSec: null, cooldownElapsed: false };
  }
  if (provider.retry_after === 0) {
    return { isLimited: true, isLocked: false, remainingSec: 0, cooldownElapsed: true };
  }
  const entry = cooldowns[provider.id];
  if (entry) {
    const remainingMs = entry.untilMs - nowMs;
    if (remainingMs > 0) {
      return {
        isLimited: true,
        isLocked: true,
        remainingSec: Math.ceil(remainingMs / 1000),
        cooldownElapsed: false,
      };
    }
    return { isLimited: true, isLocked: false, remainingSec: 0, cooldownElapsed: true };
  }
  if (typeof provider.retry_after === 'number' && provider.retry_after > 0) {
    return {
      isLimited: true,
      isLocked: true,
      remainingSec: Math.ceil(provider.retry_after),
      cooldownElapsed: false,
    };
  }
  return { isLimited: true, isLocked: false, remainingSec: null, cooldownElapsed: false };
}

function formatProviderCounts(counts?: Record<string, number>): string {
  if (!counts) return '';
  const parts: string[] = [];
  const entries: ReadonlyArray<readonly [string, string]> = [
    ['zh', '中'],
    ['ja', '日'],
    ['en', '英'],
  ];
  for (const [key, label] of entries) {
    const val = counts[key];
    if (typeof val === 'number' && Number.isFinite(val) && val > 0) {
      parts.push(`${label} ${val}`);
    }
  }
  return parts.join(' · ');
}

function formatItemStateLabel(item: ExploreItem, lab: boolean): { label: string; tone: Tone } {
  if (item.state === 'waiting') {
    if (typeof item.wait_seconds === 'number' && item.wait_seconds > 0) {
      return { label: `等待 ${Math.ceil(item.wait_seconds)} 秒`, tone: 'warn' };
    }
    return { label: '等待中', tone: 'warn' };
  }
  if (item.state === 'saving') {
    return { label: lab ? '暂存中' : '保存中', tone: 'active' };
  }
  if (item.state === 'saved') {
    return { label: lab ? '已存临时区' : '已保存', tone: 'ok' };
  }
  return ITEM_STATE_META[item.state] ?? { label: item.state, tone: 'neutral' };
}

function getToneStyle(tone: Tone): CSSProperties {
  if (tone === 'ok') {
    return {
      color: 'var(--accent-ink)',
      borderColor: 'color-mix(in srgb, var(--accent-ink) 42%, transparent)',
      backgroundColor: 'color-mix(in srgb, var(--accent-ink) 10%, transparent)',
    };
  }
  if (tone === 'warn') {
    return {
      color: 'var(--gold)',
      borderColor: 'color-mix(in srgb, var(--gold) 44%, transparent)',
      backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
    };
  }
  if (tone === 'danger') {
    return {
      color: 'var(--danger)',
      borderColor: 'color-mix(in srgb, var(--danger) 44%, transparent)',
      backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
    };
  }
  if (tone === 'active') {
    return {
      color: 'var(--accent-ink)',
      borderColor: 'color-mix(in srgb, var(--accent-ink) 46%, transparent)',
      backgroundColor: 'color-mix(in srgb, var(--accent-ink) 10%, transparent)',
    };
  }
  return {
    color: 'var(--tab-idle)',
    borderColor: 'var(--stroke-hi)',
    backgroundColor: 'color-mix(in srgb, var(--text-primary) 4%, transparent)',
  };
}

const STYLES: Record<string, CSSProperties> = {
  root: {
    position: 'relative',
    boxSizing: 'border-box',
    width: '100%',
    minWidth: 0,
    maxWidth: '100%',
    color: 'var(--text-primary)',
    display: 'flex',
    flexDirection: 'column',
    gap: 10,
    fontSize: 14,
    lineHeight: 1.45,
    overflowWrap: 'anywhere',
  },
  srOnly: {
    position: 'absolute',
    width: 1,
    height: 1,
    padding: 0,
    margin: -1,
    overflow: 'hidden',
    clipPath: 'inset(50%)',
    whiteSpace: 'nowrap',
    border: 0,
  },
  labNotice: {
    padding: '7px 10px',
    borderRadius: 8,
    border: '1px solid color-mix(in srgb, var(--gold) 36%, transparent)',
    backgroundColor: 'color-mix(in srgb, var(--gold) 8%, transparent)',
    color: 'var(--text-primary)',
    fontSize: 13,
  },
  form: {
    display: 'flex',
    flexDirection: 'column',
    gap: 8,
    minWidth: 0,
  },
  searchRow: {
    display: 'flex',
    flexWrap: 'wrap',
    gap: 6,
    alignItems: 'center',
    minWidth: 0,
  },
  input: {
    boxSizing: 'border-box',
    flex: '1 1 168px',
    minWidth: 0,
    minHeight: 34,
    padding: '6px 10px',
    borderRadius: 8,
    border: '1px solid var(--stroke-hi)',
    backgroundColor: 'var(--surface, color-mix(in srgb, var(--text-primary) 3%, transparent))',
    color: 'var(--text-primary)',
    fontSize: 14,
    fontFamily: 'inherit',
  },
  buttonPrimary: {
    boxSizing: 'border-box',
    minHeight: 34,
    padding: '6px 12px',
    borderRadius: 8,
    border: '1px solid color-mix(in srgb, var(--accent-ink) 48%, transparent)',
    backgroundColor: 'color-mix(in srgb, var(--accent-ink) 14%, transparent)',
    color: 'var(--text-primary)',
    fontSize: 14,
    fontWeight: 600,
    fontFamily: 'inherit',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
  },
  buttonSecondary: {
    boxSizing: 'border-box',
    minHeight: 33,
    padding: '4px 9px',
    borderRadius: 7,
    border: '1px solid var(--stroke-hi)',
    backgroundColor: 'transparent',
    color: 'var(--text-primary)',
    fontSize: 13,
    fontFamily: 'inherit',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
  },
  buttonCompactPrimary: {
    boxSizing: 'border-box',
    minHeight: 33,
    padding: '4px 10px',
    borderRadius: 7,
    border: '1px solid color-mix(in srgb, var(--accent-ink) 46%, transparent)',
    backgroundColor: 'color-mix(in srgb, var(--accent-ink) 13%, transparent)',
    color: 'var(--text-primary)',
    fontSize: 13,
    fontWeight: 600,
    fontFamily: 'inherit',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
  },
  pillRow: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: 6,
    minWidth: 0,
  },
  pillLabel: {
    fontSize: 13,
    color: 'var(--tab-idle)',
    marginRight: 2,
  },
  pill: {
    boxSizing: 'border-box',
    minHeight: 33,
    padding: '3px 9px',
    borderRadius: 999,
    border: '1px solid var(--stroke-hi)',
    backgroundColor: 'transparent',
    color: 'var(--tab-idle)',
    fontSize: 13,
    fontFamily: 'inherit',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
  },
  pillActive: {
    borderColor: 'color-mix(in srgb, var(--accent-ink) 50%, transparent)',
    backgroundColor: 'color-mix(in srgb, var(--accent-ink) 12%, transparent)',
    color: 'var(--text-primary)',
    fontWeight: 600,
  },
  banner: {
    padding: '8px 10px',
    borderRadius: 8,
    border: '1px solid var(--stroke-hi)',
    backgroundColor: 'var(--surface, color-mix(in srgb, var(--text-primary) 4%, transparent))',
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    fontSize: 13,
  },
  section: {
    display: 'flex',
    flexDirection: 'column',
    gap: 6,
    minWidth: 0,
  },
  sectionHeader: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 6,
    minWidth: 0,
  },
  sectionTitle: {
    fontSize: 13,
    fontWeight: 600,
    color: 'var(--tab-idle)',
  },
  providerList: {
    display: 'flex',
    flexDirection: 'column',
    gap: 6,
    minWidth: 0,
  },
  providerRow: {
    boxSizing: 'border-box',
    padding: '7px 10px',
    borderRadius: 8,
    border: '1px solid var(--stroke-hi)',
    backgroundColor: 'var(--surface, color-mix(in srgb, var(--text-primary) 3%, transparent))',
    display: 'flex',
    flexDirection: 'column',
    gap: 4,
    minWidth: 0,
  },
  providerTop: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 6,
    minWidth: 0,
  },
  providerMeta: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: 6,
    minWidth: 0,
  },
  providerNameBtn: {
    padding: 0,
    border: 'none',
    backgroundColor: 'transparent',
    color: 'var(--text-primary)',
    fontSize: 14,
    fontWeight: 600,
    fontFamily: 'inherit',
    cursor: 'pointer',
    textAlign: 'left',
  },
  providerActions: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: 6,
  },
  badge: {
    display: 'inline-flex',
    alignItems: 'center',
    padding: '1px 7px',
    borderRadius: 999,
    border: '1px solid transparent',
    fontSize: 12,
    lineHeight: 1.5,
    whiteSpace: 'nowrap',
  },
  mutedText: {
    fontSize: 13,
    color: 'var(--tab-idle)',
  },
  itemList: {
    display: 'flex',
    flexDirection: 'column',
    gap: 8,
    minWidth: 0,
  },
  itemCard: {
    boxSizing: 'border-box',
    padding: '9px 10px',
    borderRadius: 8,
    border: '1px solid var(--stroke-hi)',
    backgroundColor: 'var(--surface, color-mix(in srgb, var(--text-primary) 3%, transparent))',
    display: 'flex',
    flexDirection: 'column',
    gap: 6,
    minWidth: 0,
  },
  itemCardSelected: {
    borderColor: 'color-mix(in srgb, var(--accent-ink) 48%, transparent)',
    backgroundColor: 'color-mix(in srgb, var(--accent-ink) 7%, transparent)',
  },
  itemHeader: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'flex-start',
    justifyContent: 'space-between',
    gap: 6,
    minWidth: 0,
  },
  itemSelectBtn: {
    flex: '1 1 160px',
    minWidth: 0,
    padding: 0,
    border: 'none',
    backgroundColor: 'transparent',
    color: 'var(--text-primary)',
    fontSize: 14,
    fontWeight: 600,
    fontFamily: 'inherit',
    textAlign: 'left',
    cursor: 'pointer',
    wordBreak: 'break-word',
  },
  itemFooter: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 6,
    minWidth: 0,
  },
  itemTags: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: 5,
    minWidth: 0,
  },
  detailPanel: {
    paddingTop: 6,
    borderTop: '1px solid var(--stroke-hi)',
    display: 'flex',
    flexDirection: 'column',
    gap: 4,
    fontSize: 13,
    color: 'var(--tab-idle)',
  },
  reasonList: {
    margin: '2px 0 0',
    paddingLeft: 16,
    display: 'flex',
    flexDirection: 'column',
    gap: 2,
  },
  emptyBox: {
    padding: '12px 10px',
    borderRadius: 8,
    border: '1px dashed var(--stroke-hi)',
    color: 'var(--tab-idle)',
    fontSize: 13,
    textAlign: 'center',
  },
  disabled: {
    opacity: 0.5,
    cursor: 'not-allowed',
  },
};

export function SubtitleFinder({
  itemId,
  canonicalKey,
  initialQuery,
  lab = false,
  autoSearch = false,
  resumeId,
  onStarted,
  onSaved,
  onCaptcha,
  renderProviderInline,
  captchaRevision = 0,
}: SubtitleFinderProps) {
  const inputId = useId();
  const detailPrefix = useId();

  const [query, setQuery] = useState<string>(initialQuery);
  const [searchLang, setSearchLang] = useState<ExploreSearchLang>('all');
  const [localLangFilter, setLocalLangFilter] = useState<LocalLangFilter>('all');
  const [providerFilter, setProviderFilter] = useState<string | null>(null);
  const [providersExpanded, setProvidersExpanded] = useState<boolean>(true);

  const [session, setSession] = useState<ExploreSession | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [providerCooldowns, setProviderCooldowns] = useState<Record<string, ProviderCooldownEntry>>({});
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const [isStarting, setIsStarting] = useState<boolean>(false);
  const [isResuming, setIsResuming] = useState<boolean>(false);
  const [retryingProviders, setRetryingProviders] = useState<Set<string>>(() => new Set());
  const [pendingCheckId, setPendingCheckId] = useState<string | null>(null);
  const [pendingSaveId, setPendingSaveId] = useState<string | null>(null);

  const [errorText, setErrorText] = useState<string | null>(null);
  const [pollPausedByError, setPollPausedByError] = useState<boolean>(false);
  const [liveNotice, setLiveNotice] = useState<string>('');

  const inputRef = useRef<HTMLInputElement | null>(null);
  const mountedRef = useRef<boolean>(true);
  const epochRef = useRef<number>(0);
  const pollEpochRef = useRef<number>(0);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const activeSessionIdRef = useRef<string | null>(null);
  const dirtyQueryRef = useRef<boolean>(false);
  const savingTargetIdRef = useRef<string | null>(null);
  const onStartedRef = useRef(onStarted);
  const onSavedRef = useRef(onSaved);

  onStartedRef.current = onStarted;
  onSavedRef.current = onSaved;

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const schedulePoll = useCallback(
    (sessionId: string, reqEpoch: number, reqPollEpoch: number) => {
      clearPollTimer();
      pollTimerRef.current = setTimeout(async () => {
        pollTimerRef.current = null;
        if (
          !mountedRef.current ||
          reqEpoch !== epochRef.current ||
          reqPollEpoch !== pollEpochRef.current ||
          activeSessionIdRef.current !== sessionId
        ) {
          return;
        }
        try {
          const raw = await transport.request<ExploreSession>(
            `/api/v1/subtitles/explore/${encodeURIComponent(sessionId)}`,
            { method: 'GET', timeoutMs: REQUEST_TIMEOUT_MS }
          );
          if (
            !mountedRef.current ||
            reqEpoch !== epochRef.current ||
            reqPollEpoch !== pollEpochRef.current ||
            activeSessionIdRef.current !== sessionId
          ) {
            return;
          }
          const next = normalizeSession(raw);
          if (next.lab !== Boolean(lab)) {
            return;
          }
          const receivedAt = Date.now();
          setNowMs(receivedAt);
          setProviderCooldowns((prev) => reconcileProviderCooldowns(prev, next.providers, receivedAt, true));
          setSession(next);
          setPollPausedByError(false);

          const savingTarget = savingTargetIdRef.current;
          if (savingTarget) {
            const matched = next.items.find((it) => it.id === savingTarget);
            if (matched?.state === 'saved') {
              savingTargetIdRef.current = null;
              setLiveNotice(lab ? '字幕已存入本次临时区。' : '字幕已保存。');
              onSavedRef.current?.();
            } else if (matched?.state === 'failed') {
              savingTargetIdRef.current = null;
            }
          }

          if (next.running) {
            schedulePoll(sessionId, reqEpoch, reqPollEpoch);
          } else {
            setLiveNotice(`检索已完成，共 ${next.items.length} 条候选结果。`);
          }
        } catch (err) {
          if (
            !mountedRef.current ||
            reqEpoch !== epochRef.current ||
            reqPollEpoch !== pollEpochRef.current ||
            activeSessionIdRef.current !== sessionId
          ) {
            return;
          }
          setPollPausedByError(true);
          setErrorText(formatClientError(err, '刷新检索进度失败，已暂停刷新。'));
        }
      }, POLL_INTERVAL_MS);
    },
    [clearPollTimer, lab]
  );

  const applySessionResponse = useCallback(
    (raw: ExploreSession, reqEpoch: number, reqPollEpoch: number, options?: { notifyStarted?: boolean; syncQueryIfClean?: boolean }) => {
      const next = normalizeSession(raw);
      if (next.lab !== Boolean(lab)) {
        return;
      }
      const receivedAt = Date.now();
      activeSessionIdRef.current = next.id;
      setNowMs(receivedAt);
      setProviderCooldowns((prev) => reconcileProviderCooldowns(prev, next.providers, receivedAt, false));
      setSession(next);
      setErrorText(null);
      setPollPausedByError(false);

      if (options?.syncQueryIfClean && !dirtyQueryRef.current && next.q) {
        setQuery(next.q);
      }
      if (options?.notifyStarted && next.id) {
        onStartedRef.current?.(next.id);
      }

      const savingTarget = savingTargetIdRef.current;
      if (savingTarget) {
        const matched = next.items.find((it) => it.id === savingTarget);
        if (matched?.state === 'saved') {
          savingTargetIdRef.current = null;
          setLiveNotice(lab ? '字幕已存入本次临时区。' : '字幕已保存。');
          onSavedRef.current?.();
        } else if (matched?.state === 'failed') {
          savingTargetIdRef.current = null;
        }
      }

      if (next.running && next.id) {
        schedulePoll(next.id, reqEpoch, reqPollEpoch);
      } else {
        clearPollTimer();
      }
    },
    [clearPollTimer, lab, schedulePoll]
  );

  const startExplore = useCallback(
    async (targetQuery: string, targetLang: ExploreSearchLang) => {
      const trimmed = targetQuery.trim();
      if (!trimmed) {
        setErrorText('请输入片名或编号。');
        inputRef.current?.focus();
        return;
      }

      clearPollTimer();
      epochRef.current += 1;
      pollEpochRef.current += 1;
      const reqEpoch = epochRef.current;
      const reqPollEpoch = pollEpochRef.current;

      activeSessionIdRef.current = null;
      setSession(null);
      setProviderCooldowns({});
      savingTargetIdRef.current = null;
      setIsStarting(true);
      setIsResuming(false);
      setErrorText(null);
      setPollPausedByError(false);
      setSelectedId(null);
      setExpandedIds(new Set());
      setLocalLangFilter('all');
      setProviderFilter(null);
      setRetryingProviders(new Set());
      setPendingCheckId(null);
      setPendingSaveId(null);
      setLiveNotice('已发起多来源字幕检索…');

      const payload: {
        item_id?: number;
        canonical_key?: string;
        q: string;
        lab: boolean;
        lang: ExploreSearchLang;
      } = {
        q: trimmed,
        lab: Boolean(lab),
        lang: targetLang,
      };
      if (typeof itemId === 'number' && Number.isFinite(itemId)) {
        payload.item_id = itemId;
      }
      if (canonicalKey && canonicalKey.trim()) {
        payload.canonical_key = canonicalKey.trim();
      }

      try {
        const raw = await transport.request<ExploreSession>('/api/v1/subtitles/explore', {
          method: 'POST',
          body: JSON.stringify(payload),
          timeoutMs: REQUEST_TIMEOUT_MS,
        });
        if (!mountedRef.current || reqEpoch !== epochRef.current) {
          return;
        }
        applySessionResponse(raw, reqEpoch, reqPollEpoch, { notifyStarted: true });
      } catch (err) {
        if (!mountedRef.current || reqEpoch !== epochRef.current) {
          return;
        }
        setErrorText(formatClientError(err, '发起检索失败，请稍后重试。'));
      } finally {
        if (mountedRef.current && reqEpoch === epochRef.current) {
          setIsStarting(false);
        }
      }
    },
    [applySessionResponse, canonicalKey, clearPollTimer, itemId, lab]
  );

  const loadExistingSession = useCallback(
    async (targetId: string, syncQueryIfClean: boolean) => {
      const cleanedId = targetId.trim();
      if (!cleanedId) return;

      clearPollTimer();
      epochRef.current += 1;
      pollEpochRef.current += 1;
      const reqEpoch = epochRef.current;
      const reqPollEpoch = pollEpochRef.current;

      setIsResuming(true);
      setErrorText(null);
      setPollPausedByError(false);

      try {
        const raw = await transport.request<ExploreSession>(
          `/api/v1/subtitles/explore/${encodeURIComponent(cleanedId)}`,
          { method: 'GET', timeoutMs: REQUEST_TIMEOUT_MS }
        );
        if (!mountedRef.current || reqEpoch !== epochRef.current) {
          return;
        }
        applySessionResponse(raw, reqEpoch, reqPollEpoch, { syncQueryIfClean });
      } catch (err) {
        if (!mountedRef.current || reqEpoch !== epochRef.current) {
          return;
        }
        setErrorText(formatClientError(err, '读取之前的试查结果失败，请重新搜索。'));
      } finally {
        if (mountedRef.current && reqEpoch === epochRef.current) {
          setIsResuming(false);
        }
      }
    },
    [applySessionResponse, clearPollTimer]
  );

  const handleManualRefresh = useCallback(() => {
    const currentId = session?.id;
    if (!currentId) return;
    void loadExistingSession(currentId, false);
  }, [loadExistingSession, session?.id]);

  // Mount/unmount cleanup
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      epochRef.current += 1;
      pollEpochRef.current += 1;
      clearPollTimer();
      prevContextRef.current = null;
    };
  }, [clearPollTimer]);

  // Reset and initialize on item/lab context switch
  const prevContextRef = useRef<string | null>(null);
  const contextKey = `${lab ? 'lab' : 'item'}:${itemId ?? ''}:${canonicalKey ?? ''}`;

  useEffect(() => {
    const contextChanged = prevContextRef.current !== null && prevContextRef.current !== contextKey;
    const isInitialMount = prevContextRef.current === null;
    prevContextRef.current = contextKey;

    if (contextChanged) {
      clearPollTimer();
      epochRef.current += 1;
      pollEpochRef.current += 1;
      activeSessionIdRef.current = null;
      savingTargetIdRef.current = null;
      dirtyQueryRef.current = false;
      setQuery(initialQuery);
      setSearchLang('all');
      setSession(null);
      setProviderCooldowns({});
      setSelectedId(null);
      setExpandedIds(new Set());
      setLocalLangFilter('all');
      setProviderFilter(null);
      setErrorText(null);
      setPollPausedByError(false);
      setIsStarting(false);
      setIsResuming(false);
      setRetryingProviders(new Set());
      setPendingCheckId(null);
      setPendingSaveId(null);
      setLiveNotice('');
    }

    if (isInitialMount || contextChanged) {
      if (resumeId && resumeId.trim()) {
        void loadExistingSession(resumeId, true);
      } else if (autoSearch && initialQuery.trim()) {
        void startExplore(initialQuery, 'all');
      }
    }
  }, [autoSearch, clearPollTimer, contextKey, initialQuery, loadExistingSession, resumeId, startExplore]);

  // Sync initialQuery if user has not edited their draft
  useEffect(() => {
    if (!dirtyQueryRef.current) {
      setQuery(initialQuery);
    }
  }, [initialQuery]);

  // Handle parent switching resumeId after mount (ignore echo from our own onStarted)
  const prevResumeIdRef = useRef<string | undefined>(resumeId);
  useEffect(() => {
    const prev = prevResumeIdRef.current;
    prevResumeIdRef.current = resumeId;
    if (prev === resumeId) return;
    if (resumeId && resumeId.trim()) {
      if (resumeId.trim() === activeSessionIdRef.current) {
        return;
      }
      setSelectedId(null);
      setExpandedIds(new Set());
      setProviderFilter(null);
      setLocalLangFilter('all');
      setProviderCooldowns({});
      void loadExistingSession(resumeId, true);
    }
  }, [loadExistingSession, resumeId]);

  const providerMap = useMemo(() => {
    const map = new Map<string, ExploreProvider>();
    for (const p of session?.providers ?? []) {
      map.set(p.id, p);
    }
    return map;
  }, [session?.providers]);

  const providerLimitMap = useMemo(() => {
    const map = new Map<string, ProviderLimitInfo>();
    for (const p of session?.providers ?? []) {
      map.set(p.id, getProviderLimitInfo(p, providerCooldowns, nowMs));
    }
    return map;
  }, [nowMs, providerCooldowns, session?.providers]);

  useEffect(() => {
    let earliestUntil = Infinity;
    for (const p of session?.providers ?? []) {
      if (p.state !== 'limited') continue;
      const entry = providerCooldowns[p.id];
      if (entry && entry.untilMs > nowMs && entry.untilMs < earliestUntil) {
        earliestUntil = entry.untilMs;
      }
    }
    if (!Number.isFinite(earliestUntil)) {
      return;
    }
    const remainingMs = earliestUntil - nowMs;
    const delayMs =
      remainingMs <= 60000
        ? Math.min(1000, remainingMs + 50)
        : ((remainingMs % 60000) || 60000) + 50;
    const timer = setTimeout(() => {
      setNowMs(Date.now());
    }, delayMs);
    return () => clearTimeout(timer);
  }, [nowMs, providerCooldowns, session?.providers]);

  const activeCheckItemId = useMemo(() => {
    if (pendingCheckId) return pendingCheckId;
    const active = session?.items.find((it) => ACTIVE_CHECK_STATES.has(it.state));
    return active?.id ?? null;
  }, [pendingCheckId, session?.items]);

  const sendAction = useCallback(
    async (op: 'retry' | 'check' | 'save' | 'quick_save', key: string) => {
      const currentSessionId = session?.id;
      if (!currentSessionId) return;

      const currentNow = Date.now();
      if (op === 'retry') {
        const provider = providerMap.get(key);
        const limitInfo = getProviderLimitInfo(provider, providerCooldowns, currentNow);
        if (limitInfo.isLocked) {
          setLiveNotice(
            limitInfo.remainingSec !== null
              ? `该来源当前受限，请至少等待 ${formatCooldownWait(limitInfo.remainingSec)} 后再手动重试。`
              : '该来源当前受限，暂不可重试，请先换其他可用来源。'
          );
          return;
        }
      }

      if (op === 'check' || op === 'quick_save') {
        const targetItem = session?.items.find((it) => it.id === key);
        const provider = targetItem ? providerMap.get(targetItem.provider) : undefined;
        const limitInfo = getProviderLimitInfo(provider, providerCooldowns, currentNow);
        if (limitInfo.isLocked) {
          setLiveNotice(
            limitInfo.remainingSec !== null
              ? `该来源当前受限，暂不可选用，请等待 ${formatCooldownWait(limitInfo.remainingSec)} 后重试或换其他可用来源。`
              : '该来源当前受限，暂不可选用，请先换其他可用来源。'
          );
          return;
        }
        if (op === 'check' && activeCheckItemId !== null) {
          setLiveNotice('一次仅核验一条候选字幕，请等这次核对结束。');
          return;
        }
      }

      clearPollTimer();
      const reqEpoch = epochRef.current;
      pollEpochRef.current += 1;
      const reqPollEpoch = pollEpochRef.current;

      setErrorText(null);
      setPollPausedByError(false);

      if (op === 'retry') {
        setRetryingProviders((prev) => {
          const next = new Set(prev);
          next.add(key);
          return next;
        });
      } else if (op === 'check') {
        setPendingCheckId(key);
        setSelectedId(key);
        setLiveNotice('正在按需核验字幕正文…');
      } else if (op === 'save' || op === 'quick_save') {
        setPendingSaveId(key);
        setSelectedId(key);
        savingTargetIdRef.current = key;
        setLiveNotice(
          op === 'quick_save'
            ? lab
              ? '正在自动核验并存入临时区…'
              : '正在自动核验并保存字幕…'
            : lab
              ? '正在存入本次临时区…'
              : '正在保存字幕…'
        );
      }

      try {
        const raw = await transport.request<ExploreSession>(
          `/api/v1/subtitles/explore/${encodeURIComponent(currentSessionId)}/action`,
          {
            method: 'POST',
            body: JSON.stringify({ op, key }),
            timeoutMs: REQUEST_TIMEOUT_MS,
          }
        );
        if (
          !mountedRef.current ||
          reqEpoch !== epochRef.current ||
          activeSessionIdRef.current !== currentSessionId
        ) {
          return;
        }
        applySessionResponse(raw, reqEpoch, reqPollEpoch);
      } catch (err) {
        if (
          !mountedRef.current ||
          reqEpoch !== epochRef.current ||
          activeSessionIdRef.current !== currentSessionId
        ) {
          return;
        }
        if (op === 'save' || op === 'quick_save') {
          savingTargetIdRef.current = null;
        }
        if (session?.running) {
          setPollPausedByError(true);
        }
        const fallback =
          op === 'retry'
            ? '站点重试失败，请稍后再试。'
            : op === 'check'
              ? '正文核验请求失败，请稍后再试。'
              : lab
                ? '存入临时区失败，请稍后再试。'
                : '保存字幕失败，请稍后再试。';
        setErrorText(formatClientError(err, fallback));
      } finally {
        if (mountedRef.current && reqEpoch === epochRef.current) {
          if (op === 'retry') {
            setRetryingProviders((prev) => {
              const next = new Set(prev);
              next.delete(key);
              return next;
            });
          } else if (op === 'check') {
            setPendingCheckId((prev) => (prev === key ? null : prev));
          } else if (op === 'save' || op === 'quick_save') {
            setPendingSaveId((prev) => (prev === key ? null : prev));
          }
        }
      }
    },
    [activeCheckItemId, applySessionResponse, clearPollTimer, lab, providerCooldowns, providerMap, session?.id, session?.items, session?.running]
  );

  const lastCaptcha = useRef(captchaRevision);
  useEffect(() => {
    if (captchaRevision === lastCaptcha.current) return;
    lastCaptcha.current = captchaRevision;
    if (session?.providers.some((source) => source.id === 'javzimu' && source.state === 'captcha')) {
      void sendAction('retry', 'javzimu');
    }
  }, [captchaRevision, sendAction, session]);

  const handleSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    void startExplore(query, searchLang);
  };

  const toggleExpand = (id: string) => {
    setSelectedId(id);
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const providerNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const p of session?.providers ?? []) {
      map.set(p.id, p.name || p.id);
    }
    return map;
  }, [session?.providers]);

  const langCounts = useMemo(() => {
    const counts = { all: 0, zh: 0, ja: 0, en: 0, other: 0 };
    for (const item of session?.items ?? []) {
      counts.all += 1;
      const buckets = getLangBuckets(item.lang_tag);
      if (buckets.length === 0) {
        counts.other += 1;
      } else {
        for (const b of buckets) {
          counts[b] += 1;
        }
      }
    }
    return counts;
  }, [session?.items]);

  const filteredItems = useMemo(() => {
    const all = session?.items ?? [];
    return all.filter((it) => {
      if (providerFilter && it.provider !== providerFilter) return false;
      return matchesLocalLang(it.lang_tag, localLangFilter);
    });
  }, [localLangFilter, providerFilter, session?.items]);

  const providerSummary = useMemo(() => {
    const list = session?.providers ?? [];
    const total = list.length;
    const finished = list.filter((p) => !ACTIVE_PROVIDER_STATES.has(p.state)).length;
    return { total, finished };
  }, [session?.providers]);

  const showJapaneseFallbackTip = useMemo(() => {
    if (!session || session.running || searchLang !== 'all') return false;
    const hasUsableZh = session.items.some(
      (it) => getLangBuckets(it.lang_tag).includes('zh') && it.state !== 'failed'
    );
    if (hasUsableZh) return false;
    const hasUsableJa = session.items.some(
      (it) => getLangBuckets(it.lang_tag).includes('ja') && it.state !== 'failed'
    );
    if (!hasUsableJa) return false;
    if (session.hint && session.hint.includes('手动翻译')) return false;
    return true;
  }, [session, searchLang]);

  const hasOtherResult = !!providerFilter && session?.items.some((it) =>
    it.provider !== providerFilter && matchesLocalLang(it.lang_tag, localLangFilter) &&
    (it.state === 'verified' || (it.state === 'found' && !providerLimitMap.get(it.provider)?.isLocked))
  );

  const sanitizedHint = useMemo(() => sanitizeUserMessage(session?.hint), [session?.hint]);

  return (
    <section style={STYLES.root} aria-label={lab ? '字幕独立试查工作台' : '在线字幕检索'}>
      {lab && !session ? (
        <div style={STYLES.labNotice} role="note">
          用影片编号试查 AVSubtitles。结果在这里保留 20 分钟，不加入片库。
        </div>
      ) : null}

      <form style={STYLES.form} onSubmit={handleSubmit} noValidate>
        <div style={STYLES.searchRow}>
          <input
            ref={inputRef}
            id={inputId}
            type="search"
            value={query}
            onChange={(e) => {
              dirtyQueryRef.current = true;
              if (session || isStarting || isResuming) {
                clearPollTimer();
                epochRef.current += 1;
                pollEpochRef.current += 1;
                activeSessionIdRef.current = null;
                savingTargetIdRef.current = null;
                setIsStarting(false);
                setIsResuming(false);
                setSession(null);
                setProviderCooldowns({});
                setLiveNotice('');
              }
              setQuery(e.target.value);
              if (errorText) setErrorText(null);
            }}
            placeholder={lab ? "输入影片编号" : "输入片名或番号"}
            aria-label="字幕检索关键词"
            style={STYLES.input}
            autoComplete="off"
          />
          <button
            type="submit"
            disabled={isStarting}
            style={{
              ...STYLES.buttonPrimary,
              ...(isStarting ? STYLES.disabled : {}),
            }}
          >
            {isStarting ? '检索中…' : session ? '重新搜索' : '搜字幕'}
          </button>
        </div>

        <div style={STYLES.pillRow} role="group" aria-label="搜索语言">
          <span style={STYLES.pillLabel}>搜索语言</span>
          {SEARCH_LANG_OPTIONS.map((opt) => {
            const active = searchLang === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                aria-pressed={active}
                onClick={() => setSearchLang(opt.value)}
                style={{
                  ...STYLES.pill,
                  ...(active ? STYLES.pillActive : {}),
                }}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      </form>

      <div aria-live="polite" style={STYLES.srOnly}>
        {liveNotice}
      </div>

      {errorText ? (
        <div style={{ ...STYLES.banner, ...getToneStyle('danger') }} role="alert">
          <span>{errorText}</span>
          {pollPausedByError && session?.id ? (
            <button type="button" onClick={handleManualRefresh} style={STYLES.buttonSecondary}>
              刷新进度
            </button>
          ) : null}
        </div>
      ) : null}

      {isResuming && !session ? (
        <div style={STYLES.banner} aria-busy="true">
          <span>正在读取上次试查记录…</span>
        </div>
      ) : null}

      {sanitizedHint ? (
        <div style={{ ...STYLES.banner, ...getToneStyle('neutral') }} role="status">
          <span>{sanitizedHint}</span>
        </div>
      ) : null}

      {showJapaneseFallbackTip ? (
        <div style={{ ...STYLES.banner, ...getToneStyle('warn') }} role="status">
          <span>
            {lab
              ? '还没找到可用的中文字幕，可以先选用日语字幕。'
              : '还没找到可用的中文字幕。保存日语字幕后，可从播放器的字幕菜单选择翻译。'}
          </span>
        </div>
      ) : null}

      {session ? (
        <>
          <div style={STYLES.section}>
            <div style={STYLES.sectionHeader}>
              <span style={STYLES.sectionTitle}>
                字幕来源（{providerSummary.finished}/{providerSummary.total}
                {providerSummary.finished < providerSummary.total ? ' · 搜索中' : ''}）
              </span>
              <button
                type="button"
                onClick={() => setProvidersExpanded((prev) => !prev)}
                aria-expanded={providersExpanded}
                style={STYLES.buttonSecondary}
              >
                {providersExpanded ? '收起站点' : '展开站点'}
              </button>
            </div>

            {providersExpanded ? (
              <div style={STYLES.providerList}>
                {session.providers.map((provider) => {
                  const meta = PROVIDER_STATE_META[provider.state] ?? {
                    label: provider.state,
                    tone: 'neutral' as Tone,
                  };
                  const countLabel = formatProviderCounts(provider.counts);
                  const providerMsg = sanitizeUserMessage(provider.message);
                  const isRetrying = retryingProviders.has(provider.id);
                  const limitInfo = providerLimitMap.get(provider.id) ?? {
                    isLimited: false,
                    isLocked: false,
                    remainingSec: null,
                    cooldownElapsed: false,
                  };
                  const canRetry =
                    !NON_RETRYABLE_PROVIDER_STATES.has(provider.state) &&
                    !isRetrying &&
                    !limitInfo.isLocked;
                  const isFiltered = providerFilter === provider.id;
                  const hasVerifiedForProvider =
                    limitInfo.isLocked &&
                    session.items.some((it) => it.provider === provider.id && it.state === 'verified');
                  const badgeLabel =
                    limitInfo.isLimited && limitInfo.isLocked && limitInfo.remainingSec !== null
                      ? `受限 · ${formatCooldownWait(limitInfo.remainingSec)}`
                      : limitInfo.cooldownElapsed
                        ? '可手动重试'
                        : meta.label;
                  const retryBtnLabel = isRetrying ? '重试中…' : limitInfo.isLocked ? '暂时受限' : '单站重试';

                  return (
                    <div
                      key={provider.id}
                      style={{
                        ...STYLES.providerRow,
                        ...(isFiltered ? STYLES.itemCardSelected : {}),
                      }}
                    >
                      <div style={STYLES.providerTop}>
                        <div style={STYLES.providerMeta}>
                          <button
                            type="button"
                            onClick={() =>
                              setProviderFilter((prev) => (prev === provider.id ? null : provider.id))
                            }
                            aria-pressed={isFiltered}
                            title={isFiltered ? '点击取消按此站点筛选' : '点击仅看此站点结果'}
                            style={STYLES.providerNameBtn}
                          >
                            {provider.name || provider.id}
                          </button>
                          <span style={{ ...STYLES.badge, ...getToneStyle(meta.tone) }}>
                            {badgeLabel}
                          </span>
                          {countLabel ? <span style={STYLES.mutedText}>{countLabel}</span> : null}
                        </div>

                        <div style={STYLES.providerActions}>
                          {provider.id === 'javzimu' && provider.state === 'captcha' && onCaptcha ? (
                            <button
                              type="button"
                              onClick={() => onCaptcha(provider.id)}
                              style={STYLES.buttonCompactPrimary}
                            >
                              前往验证
                            </button>
                          ) : null}
                          {!NON_RETRYABLE_PROVIDER_STATES.has(provider.state) ? (
                            <button
                              type="button"
                              disabled={!canRetry}
                              title={
                                limitInfo.isLocked
                                  ? limitInfo.remainingSec !== null
                                    ? `该来源受限，至少还需等待 ${formatCooldownWait(limitInfo.remainingSec)}`
                                    : '该来源当前受限，暂不可重试'
                                  : '仅重新查询该来源'
                              }
                              onClick={() => void sendAction('retry', provider.id)}
                              style={{
                                ...STYLES.buttonSecondary,
                                ...(!canRetry ? STYLES.disabled : {}),
                              }}
                            >
                              {retryBtnLabel}
                            </button>
                          ) : null}
                        </div>
                      </div>
                      {limitInfo.cooldownElapsed ? (
                        <div style={STYLES.mutedText}>可以重新核对了。</div>
                      ) : providerMsg ? (
                        <div style={STYLES.mutedText} role="status">
                          {providerMsg}{hasVerifiedForProvider && ' 已核对的字幕仍可保存。'}
                        </div>
                      ) : null}
                      {renderProviderInline ? renderProviderInline(provider.id) : null}
                    </div>
                  );
                })}
              </div>
            ) : null}
          </div>

          <div style={STYLES.section}>
            <div style={STYLES.sectionHeader}>
              <span style={STYLES.sectionTitle}>
                找到的字幕（{filteredItems.length}
                {filteredItems.length !== session.items.length ? `/${session.items.length}` : ''}）
              </span>
              {activeCheckItemId ? (
                <span style={STYLES.mutedText}>一次核验一条，完成后可核验下一条</span>
              ) : null}
            </div>

            {session.items.length > 0 ? (
              <div style={STYLES.pillRow} role="group" aria-label="筛选已有结果语言">
                {(
                  [
                    { value: 'all', label: `全部 ${langCounts.all}` },
                    { value: 'zh', label: `中文 ${langCounts.zh}` },
                    { value: 'ja', label: `日语 ${langCounts.ja}` },
                    { value: 'en', label: `英语 ${langCounts.en}` },
                    ...(langCounts.other > 0
                      ? [{ value: 'other' as const, label: `其他 ${langCounts.other}` }]
                      : []),
                  ] as ReadonlyArray<{ value: LocalLangFilter; label: string }>
                ).map((opt) => {
                  const active = localLangFilter === opt.value;
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setLocalLangFilter(opt.value)}
                      style={{
                        ...STYLES.pill,
                        ...(active ? STYLES.pillActive : {}),
                      }}
                    >
                      {opt.label}
                    </button>
                  );
                })}

                {providerFilter ? (
                  <button
                    type="button"
                    onClick={() => setProviderFilter(null)}
                    style={{ ...STYLES.pill, ...STYLES.pillActive }}
                  >
                    站点：{providerNameMap.get(providerFilter) ?? providerFilter} ×
                  </button>
                ) : null}
              </div>
            ) : null}

            {providerFilter && providerLimitMap.get(providerFilter)?.isLocked && hasOtherResult ? (
              <button type="button" onClick={() => setProviderFilter(null)} style={STYLES.buttonSecondary}>
                查看其他可用来源
              </button>
            ) : null}

            {filteredItems.length === 0 ? (
              <div style={STYLES.emptyBox}>
                {session.running
                  ? '正在逐站获取候选字幕，请稍候…'
                  : session.items.length > 0
                    ? '当前筛选条件下没有候选，可切换语言或清除站点筛选。'
                    : '尚未收到可展示的候选字幕，可查看各站点状态或尝试更换关键词。'}
              </div>
            ) : (
              <div style={STYLES.itemList}>
                {filteredItems.map((item) => {
                  const isSelected = selectedId === item.id;
                  const isExpanded = expandedIds.has(item.id);
                  const detailId = `${detailPrefix}-${item.id}`;
                  const stateMeta = formatItemStateLabel(item, lab);
                  const providerObj = providerMap.get(item.provider);
                  const providerLabel = providerNameMap.get(item.provider) ?? item.provider;
                  const providerMsg = sanitizeUserMessage(providerObj?.message);
                  const providerLimitInfo = providerLimitMap.get(item.provider);
                  const itemMsg = sanitizeUserMessage(item.message);
                  const isThisChecking =
                    pendingCheckId === item.id || ACTIVE_CHECK_STATES.has(item.state);
                  const checkLockedByOther =
                    activeCheckItemId !== null && activeCheckItemId !== item.id;
                  const isThisSaving = pendingSaveId === item.id || item.state === 'saving';
                  const canTriggerCheck = item.state === 'found' || item.state === 'failed';
                  const checkLockedByLimit = Boolean(canTriggerCheck && providerLimitInfo?.isLocked);
                  const canSave = item.state === 'verified';
                  const limitCardHint = providerMsg || '这个来源暂时受限。';
                  const compactLimitLine = checkLockedByLimit && item.state === 'failed'
                    ? limitCardHint : providerLimitInfo?.cooldownElapsed ? '' : itemMsg;

                  const hasValidFirst =
                    typeof item.detail?.first === 'number' &&
                    Number.isFinite(item.detail.first) &&
                    item.detail.first >= 0;
                  const hasValidLast =
                    typeof item.detail?.last === 'number' &&
                    Number.isFinite(item.detail.last) &&
                    item.detail.last >= 0;
                  const detailSummary = item.detail
                    ? [
                        typeof item.detail.cues === 'number' && Number.isFinite(item.detail.cues)
                          ? `${item.detail.cues} 条字幕`
                          : '',
                        typeof item.detail.dialogue === 'number'
                          ? item.detail.dialogue + ' 条有效对白' : '',
                        typeof item.detail.shown === 'number'
                          ? '共显示 ' + formatTimestamp(item.detail.shown) : '',
                        hasValidFirst && hasValidLast
                          ? `${formatTimestamp(item.detail.first as number)} – ${formatTimestamp(item.detail.last as number)}`
                          : hasValidFirst
                            ? `首条时间：${formatTimestamp(item.detail.first as number)}`
                            : hasValidLast
                              ? `末条时间：${formatTimestamp(item.detail.last as number)}`
                              : '',
                        item.detail.encoding ? `${item.detail.encoding}` : '',
                      ]
                        .filter(Boolean)
                        .join(' · ')
                    : '';

                  return (
                    <article
                      key={item.id}
                      style={{
                        ...STYLES.itemCard,
                        ...(isSelected ? STYLES.itemCardSelected : {}),
                      }}
                    >
                      <div style={STYLES.itemHeader}>
                        <button
                          type="button"
                          onClick={() => setSelectedId(item.id)}
                          aria-pressed={isSelected}
                          style={STYLES.itemSelectBtn}
                        >
                          {item.provider === 'avsubtitles'
                            ? item.name.replace(/\.(\d+)\.(?:zh|zh-cn|zh-tw|en|ja)\.srt$/i, ' · 版本 $1')
                            : item.name}
                        </button>
                        <span style={{ ...STYLES.badge, ...getToneStyle(stateMeta.tone) }}>
                          {stateMeta.label}
                        </span>
                      </div>

                      <div style={STYLES.itemFooter}>
                        <div style={STYLES.itemTags}>
                          <span style={{ ...STYLES.badge, ...getToneStyle('neutral') }}>
                            {formatLangLabel(item)}
                          </span>
                          <span style={{ ...STYLES.badge, ...getToneStyle('neutral') }}>
                            {providerLabel}
                          </span>
                          <span style={{ ...STYLES.badge, ...getToneStyle('neutral') }}>
                            {formatScore(item.score)}分 · {formatScoreKindShort(item.score_kind)}
                          </span>
                        </div>

                        <div style={STYLES.providerActions}>
                          {canTriggerCheck ? (
                            <button
                              type="button"
                              disabled={isThisChecking || isThisSaving || checkLockedByLimit}
                              title={
                                checkLockedByLimit
                                  ? limitCardHint
                                  : lab
                                    ? '自动下载核验并存入本次临时区'
                                    : '自动下载核验并直接选用这条字幕'
                              }
                              onClick={() => void sendAction('quick_save', item.id)}
                              style={{
                                ...STYLES.buttonCompactPrimary,
                                ...(isThisChecking || isThisSaving || checkLockedByLimit
                                  ? STYLES.disabled
                                  : {}),
                              }}
                            >
                              {checkLockedByLimit
                                ? '来源受限'
                                : isThisSaving || isThisChecking
                                  ? '选用中…'
                                  : item.state === 'failed'
                                    ? '重试选用'
                                    : lab
                                      ? '核验并暂存'
                                      : '选用字幕'}
                            </button>
                          ) : null}

                          {canSave ? (
                            <button
                              type="button"
                              disabled={isThisSaving}
                              onClick={() => void sendAction('save', item.id)}
                              style={{
                                ...STYLES.buttonCompactPrimary,
                                ...(isThisSaving ? STYLES.disabled : {}),
                              }}
                            >
                              {isThisSaving
                                ? lab
                                  ? '暂存中…'
                                  : '选用中…'
                                : lab
                                  ? '存入临时区'
                                  : '选用字幕'}
                            </button>
                          ) : null}

                          <button
                            type="button"
                            aria-expanded={isExpanded}
                            aria-controls={detailId}
                            onClick={() => toggleExpand(item.id)}
                            style={STYLES.buttonSecondary}
                          >
                            {isExpanded ? '收起' : '详情'}
                          </button>
                        </div>
                      </div>

                      {!isExpanded && item.state !== 'saved' && compactLimitLine ? (
                        <div style={STYLES.mutedText}>{compactLimitLine}</div>
                      ) : null}

                      {isExpanded ? (
                        <div id={detailId} style={STYLES.detailPanel}>
                          <div>
                            {formatScoreKindDetail(item.score_kind)}
                          </div>
                          {compactLimitLine ? <div>{compactLimitLine}</div> : null}
                          {item.state === 'waiting' &&
                          typeof item.wait_seconds === 'number' &&
                          item.wait_seconds > 0 ? (
                            <div>按站点要求还需等 {Math.ceil(item.wait_seconds)} 秒</div>
                          ) : null}
                          {detailSummary ? <div>{detailSummary}</div> : null}
                          {item.reasons.length > 0 ? (
                            <div>
                              <div>评分依据</div>
                              <ul style={STYLES.reasonList}>
                                {item.reasons.map((reason, idx) => (
                                  <li key={`${item.id}-reason-${idx}`}>
                                    {sanitizeUserMessage(reason)}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          ) : (
                            <div>暂无更多评分理由。</div>
                          )}
                        </div>
                      ) : null}
                    </article>
                  );
                })}
              </div>
            )}
          </div>
        </>
      ) : null}
    </section>
  );
}
