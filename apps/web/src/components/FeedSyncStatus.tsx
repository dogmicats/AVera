import React, { useEffect, useState } from 'react';
import { AlertCircle, CheckCircle2, ChevronDown, RefreshCw } from 'lucide-react';
import type { CaretakerJob, SourceSyncHealth, SourceSyncHealthStatus } from '@/api/averaV1';
import type { PoolIntakeFeed } from '@/components/WorkSources';
import { GlassCapsule } from '@/components/ui/GlassKit';

const VALID_HEALTH_STATUSES = new Set<SourceSyncHealthStatus>([
  'ok',
  'verification_required',
  'expiring',
  'stale',
  'offline',
  'rate_limited',
  'partial',
  'restoring',
  'blocked',
  'cache_only',
]);

const STATUS_SEVERITY: Record<SourceSyncHealthStatus, number> = {
  verification_required: 100,
  blocked: 90,
  offline: 80,
  rate_limited: 70,
  cache_only: 65,
  partial: 60,
  stale: 50,
  expiring: 40,
  restoring: 30,
  ok: 0,
};

const STATUS_LABELS: Record<SourceSyncHealthStatus, string> = {
  ok: '状态正常',
  verification_required: '需重新验证',
  expiring: '登录即将到期',
  stale: '检查已过期',
  offline: '网络暂不可达',
  rate_limited: '来源限流中',
  partial: '本轮部分完成',
  restoring: '补查恢复中',
  blocked: '来源暂受限',
  cache_only: '暂用旧清单',
};

const STATUS_SHORT_LABELS: Record<SourceSyncHealthStatus, string> = {
  ok: '正常',
  verification_required: '需验证',
  expiring: '将到期',
  stale: '已过期',
  offline: '断网',
  rate_limited: '限流中',
  partial: '部分完成',
  restoring: '补查中',
  blocked: '已受阻',
  cache_only: '旧清单',
};

export type HealthTone = 'ok' | 'info' | 'warn' | 'danger';

const RAW_URI_RE = /(?:https?:\/\/|ftp:\/\/|file:\/\/|magnet:|ed2k:|thunder:|urn:btih:|xt=urn:btih:)[^\s"'<>，。；、）)]+/gi;
const FEED_KEY_RE = /@feed\.[^\s"'<>，。；、）)]+/gi;
const SECRET_KV_RE = /(?:cookie|set-cookie|authorization|bearer|access_token|refresh_token|api[_-]?key|token|secret|password|passwd|session[_-]?id)\s*[:=]\s*[^\s,;，。；]+/gi;
const WIN_PATH_RE = /(?:[A-Za-z]:\\|\\\\)[^\s"'<>，。；、）)]+/g;
const UNIX_PATH_RE = /(^|[\s（(：:])\/[A-Za-z0-9._-]+(?:\/[A-Za-z0-9._-]+)+/g;
const HTML_TAG_RE = /<[^>]*>/g;
const TECHNICAL_DUMP_RE = /(?:traceback\s*\(most recent call last\)|file\s+"[^"]+",\s+line\s+\d+|errno\s*\d+|stack\s*trace|exception:|error:\s*\[winerror)/i;

export function sanitizeSourceLabel(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  const cleaned = raw
    .replace(HTML_TAG_RE, '')
    .replace(RAW_URI_RE, '')
    .replace(FEED_KEY_RE, '')
    .replace(SECRET_KV_RE, '')
    .replace(WIN_PATH_RE, '')
    .replace(UNIX_PATH_RE, '$1')
    .replace(/\s+/g, ' ')
    .trim();
  if (!cleaned || TECHNICAL_DUMP_RE.test(cleaned)) return '';
  return cleaned.length > 80 ? `${cleaned.slice(0, 79)}…` : cleaned;
}

export function sanitizeHealthText(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  const source = raw.trim();
  if (!source || TECHNICAL_DUMP_RE.test(source)) return '';
  const cleaned = source
    .replace(HTML_TAG_RE, '')
    .replace(RAW_URI_RE, '')
    .replace(FEED_KEY_RE, '')
    .replace(SECRET_KV_RE, '')
    .replace(WIN_PATH_RE, '')
    .replace(UNIX_PATH_RE, '$1')
    .replace(/\s+/g, ' ')
    .replace(/^[：:·,，、;；\-\s]+|[：:·,，、;；\-\s]+$/g, '')
    .trim();
  if (!cleaned || !/[\u4e00-\u9fff]/.test(cleaned)) return '';
  return cleaned.length > 200 ? `${cleaned.slice(0, 199)}…` : cleaned;
}

function parseIsoMs(iso?: string | null): number | null {
  if (typeof iso !== 'string') return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  const ms = Date.parse(trimmed);
  return Number.isNaN(ms) ? null : ms;
}

function safeInt(val: unknown): number | null {
  if (typeof val !== 'number' || !Number.isFinite(val)) return null;
  return Math.max(0, Math.trunc(val));
}

export function normalizeSourceHealth(raw?: SourceSyncHealth | null): SourceSyncHealth | null {
  if (!raw || typeof raw !== 'object') return null;
  if (typeof raw.status !== 'string' || !VALID_HEALTH_STATUSES.has(raw.status as SourceSyncHealthStatus)) {
    return null;
  }
  return {
    status: raw.status as SourceSyncHealthStatus,
    message: typeof raw.message === 'string' ? raw.message : null,
    next_step: typeof raw.next_step === 'string' ? raw.next_step : null,
    source_ok_at: typeof raw.source_ok_at === 'string' && parseIsoMs(raw.source_ok_at) !== null ? raw.source_ok_at.trim() : null,
    observed_at: typeof raw.observed_at === 'string' && parseIsoMs(raw.observed_at) !== null ? raw.observed_at.trim() : null,
    imported_at: typeof raw.imported_at === 'string' && parseIsoMs(raw.imported_at) !== null ? raw.imported_at.trim() : null,
    next_at: typeof raw.next_at === 'string' && parseIsoMs(raw.next_at) !== null ? raw.next_at.trim() : null,
    retry_at: typeof raw.retry_at === 'string' && parseIsoMs(raw.retry_at) !== null ? raw.retry_at.trim() : null,
    new_count: safeInt(raw.new_count),
    repaired_count: safeInt(raw.repaired_count),
    unchanged_count: safeInt(raw.unchanged_count),
    held_link_count: safeInt(raw.held_link_count),
    folded_count: safeInt(raw.folded_count),
    unresolved: safeInt(raw.unresolved),
    visible_count: safeInt(raw.visible_count),
    has_snapshot: typeof raw.has_snapshot === 'boolean' ? raw.has_snapshot : null,
  };
}

export function isHealthAbnormal(health?: SourceSyncHealth | null): boolean {
  const normalized = normalizeSourceHealth(health);
  return Boolean(normalized && normalized.status !== 'ok');
}

export function getHealthStatusLabel(status: SourceSyncHealthStatus): string {
  return STATUS_LABELS[status];
}

export function getHealthShortLabel(status: SourceSyncHealthStatus): string {
  return STATUS_SHORT_LABELS[status];
}

export function getHealthTone(status: SourceSyncHealthStatus): HealthTone {
  if (status === 'ok') return 'ok';
  if (status === 'verification_required' || status === 'blocked') return 'danger';
  if (status === 'restoring') return 'info';
  return 'warn';
}

export function getHealthSeverity(health?: SourceSyncHealth | null): number {
  const normalized = normalizeSourceHealth(health);
  return normalized ? STATUS_SEVERITY[normalized.status] : 0;
}

export function formatHealthRelativeTime(iso?: string | null): string {
  const ms = parseIsoMs(iso);
  if (ms === null) return '';
  const diffMin = Math.floor((Date.now() - ms) / 60_000);
  if (diffMin < 1) return '刚刚';
  if (diffMin < 60) return `${diffMin} 分钟前`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr} 小时前`;
  return `${Math.floor(diffHr / 24)} 天前`;
}

export function formatHealthClock(iso?: string | null): string {
  const ms = parseIsoMs(iso);
  if (ms === null) return '';
  const d = new Date(ms);
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  ) {
    return `今天 ${hm}`;
  }
  const sameYear = d.getFullYear() === now.getFullYear();
  return sameYear
    ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hm}`
    : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hm}`;
}

export function formatHealthFuture(iso?: string | null): string {
  const ms = parseIsoMs(iso);
  if (ms === null) return '';
  const diffMin = Math.ceil((ms - Date.now()) / 60_000);
  if (diffMin <= 0) return '即将检查';
  if (diffMin < 60) return `${diffMin} 分钟后`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) {
    const remMin = diffMin % 60;
    return remMin > 0 && diffHr < 6 ? `${diffHr} 小时 ${remMin} 分钟后` : `${diffHr} 小时后`;
  }
  return formatHealthClock(iso);
}

export function formatFeedScheduleLabel(mode?: string, slaMinutes?: number): string {
  if (mode === 'immediate') {
    const mins = Math.max(15, slaMinutes || 60);
    return mins >= 60 ? `每 ${Math.round(mins / 60)} 小时自动` : `每 ${mins} 分钟自动`;
  }
  if (mode === 'night_only') return '仅夜间自动';
  if (mode === 'manual') return '仅手动同步';
  return '';
}

export function isFeedLegacyStale(iso?: string | null, slaMinutes?: number): boolean {
  const ms = parseIsoMs(iso);
  if (ms === null) return true;
  const thresholdMin = Math.max(120, (slaMinutes || 360) * 1.5);
  return (Date.now() - ms) / 60_000 > thresholdMin;
}

export interface DescribedSourceHealth {
  status: SourceSyncHealthStatus;
  statusLabel: string;
  shortLabel: string;
  tone: HealthTone;
  summary: string;
  nextStep: string;
  sourceOkRel: string;
  sourceOkClock: string;
  nextRel: string;
  retryRel: string;
}

export function describeSourceHealth(health: SourceSyncHealth): DescribedSourceHealth {
  const status = health.status;
  const statusLabel = getHealthStatusLabel(status);
  const shortLabel = getHealthShortLabel(status);
  const tone = getHealthTone(status);
  const serverMsg = sanitizeHealthText(health.message);
  const nextStep = sanitizeHealthText(health.next_step);
  const sourceOkRel = formatHealthRelativeTime(health.source_ok_at);
  const sourceOkClock = formatHealthClock(health.source_ok_at);
  const nextRel = formatHealthFuture(health.next_at);
  const retryRel = formatHealthFuture(health.retry_at);
  const keepNote = health.has_snapshot === true ? '原有作品已保留。' : '';

  let summary = serverMsg;
  if (!summary) {
    switch (status) {
      case 'ok':
        summary = sourceOkRel ? `上次从来源更新于 ${sourceOkRel}` : '还没有首次更新时间';
        break;
      case 'verification_required':
        summary = `登录已失效${sourceOkRel ? `，上次成功更新在 ${sourceOkRel}` : ''}。${keepNote || '原有作品已保留，'}重新验证后会补查遗漏。`;
        break;
      case 'expiring':
        summary = `登录即将到期，请在原站重新验证。${keepNote}`;
        break;
      case 'stale':
        summary = `来源较久未获得新数据${sourceOkRel ? `（上次成功在 ${sourceOkRel}）` : ''}。${keepNote}`;
        break;
      case 'offline':
        summary = `当前无法连接来源${retryRel ? `，预计 ${retryRel}重试` : ''}。${keepNote || '原有作品已保留，'}网络恢复后会继续检查。`;
        break;
      case 'rate_limited':
        summary = `来源暂时限制了访问频率${retryRel ? `，请 ${retryRel}后再试` : '，请稍后再试'}。${keepNote}`;
        break;
      case 'partial':
        summary = `还没收到完整清单，仍显示上次更新的内容。${keepNote || '原有作品已保留。'}`;
        break;
      case 'restoring':
        summary = '正在核对并补齐遗漏，可以先离开。';
        break;
      case 'blocked':
        summary = `来源当前受限或授权不足，暂未获取新数据。${keepNote || '原有作品已保留。'}`;
        break;
      case 'cache_only':
        summary = `来源还没返回新资料，暂时显示上次的清单${sourceOkRel ? `（上次成功在 ${sourceOkRel}）` : ''}，原有作品不受影响。`;
        break;
    }
  } else if (
    status !== 'ok' &&
    status !== 'restoring' &&
    health.has_snapshot === true &&
    !/保留|不影响|不受影响|旧清单/.test(summary)
  ) {
    summary = `${summary.replace(/[。！!]?$/, '')}，原有作品已保留。`;
  }

  return {
    status,
    statusLabel,
    shortLabel,
    tone,
    summary,
    nextStep,
    sourceOkRel,
    sourceOkClock,
    nextRel,
    retryRel,
  };
}

function isContinuingSync(sync?: { last_status?: string | null; last_error?: string | null } | null): boolean {
  if (!sync) return false;
  if (sync.last_status === 'continuing') return true;
  const err = String(sync.last_error || '');
  return Boolean(err && /系统将接着查|无需重试/.test(err));
}

export function getFeedIssuePriority(feed: PoolIntakeFeed): number {
  const health = normalizeSourceHealth(feed.sync?.health);
  if (health) return getHealthSeverity(health);
  const sync = feed.sync;
  if (!sync || isContinuingSync(sync)) return 0;
  if (sync.last_error || sync.last_status === 'error' || sync.last_status === 'failed') return 55;
  if (sync.kind === 'plugin_job' && sync.last_ok_at && isFeedLegacyStale(sync.last_ok_at, sync.sla_minutes)) return 20;
  return 0;
}

export function selectFocusedIntakeFeed(
  feeds: PoolIntakeFeed[],
  selectedChannel: string,
): { focused?: PoolIntakeFeed; otherIssues: PoolIntakeFeed[] } {
  if (!feeds.length) return { focused: undefined, otherIssues: [] };
  if (selectedChannel) {
    const exact = feeds.find((f) => f.key === selectedChannel);
    if (exact) return { focused: exact, otherIssues: [] };
    const matchedByChannel = feeds.filter((f) => f.channel === selectedChannel);
    if (!matchedByChannel.length) return { focused: undefined, otherIssues: [] };
    const ranked = [...matchedByChannel].sort((a, b) => getFeedIssuePriority(b) - getFeedIssuePriority(a));
    const withIssue = ranked.filter((f) => getFeedIssuePriority(f) > 0);
    if (withIssue.length > 0) {
      return { focused: withIssue[0], otherIssues: withIssue.slice(1) };
    }
    return {
      focused: matchedByChannel.find((f) => f.sync?.kind === 'plugin_job') ?? matchedByChannel.find((f) => Boolean(f.sync)),
      otherIssues: [],
    };
  }

  const issueFeeds = feeds
    .filter((f) => getFeedIssuePriority(f) > 0)
    .sort((a, b) => getFeedIssuePriority(b) - getFeedIssuePriority(a));
  if (issueFeeds.length > 0) {
    return { focused: issueFeeds[0], otherIssues: issueFeeds.slice(1) };
  }
  const fallback = feeds.find((f) => f.sync?.kind === 'plugin_job') ?? feeds.find((f) => Boolean(f.sync));
  return { focused: fallback, otherIssues: [] };
}

export function isCaretakerJobAbnormal(job: CaretakerJob): boolean {
  const health = normalizeSourceHealth(job.health);
  if (health) return health.status !== 'ok';
  return Boolean(job.last_error) || job.status === 'error' || job.status === 'failed';
}

export function formatSyncResultToast(
  label: string,
  res: { ok?: boolean; summary?: string; error?: string; health?: SourceSyncHealth },
): { message: string; tone: 'accent' | 'info' | 'danger' } {
  const safeLabel = sanitizeSourceLabel(label) || '来源';
  const health = normalizeSourceHealth(res.health);
  if (health) {
    const info = describeSourceHealth(health);
    if (health.status === 'ok') {
      const counts: string[] = [];
      if (health.new_count !== null && health.new_count !== undefined) {
        counts.push(health.new_count > 0 ? `新增 ${health.new_count} 部` : '本次无新增');
      }
      if (health.repaired_count && health.repaired_count > 0) {
        counts.push(`补齐 ${health.repaired_count} 部`);
      }
      if (health.unresolved && health.unresolved > 0) {
        counts.push(`待核对 ${health.unresolved} 项`);
      }
      const safeServerMsg = sanitizeHealthText(health.message) || sanitizeHealthText(res.summary);
      const detail = safeServerMsg || counts.join('，') || '同步完成';
      return { message: `「${safeLabel}」${detail}`, tone: 'accent' };
    }
    return {
      message: `「${safeLabel}」${info.statusLabel}：${info.summary}`,
      tone: info.tone === 'danger' ? 'danger' : 'info',
    };
  }
  const safeErr = sanitizeHealthText(res.error);
  const safeSummary = sanitizeHealthText(res.summary);
  if (res.ok === false || safeErr) {
    return {
      message: `「${safeLabel}」${safeErr || '本次同步未完成，请核对来源状态'}`,
      tone: 'danger',
    };
  }
  return {
    message: safeSummary ? `「${safeLabel}」${safeSummary}` : `「${safeLabel}」同步完成`,
    tone: 'accent',
  };
}

function toneBoxClass(tone: HealthTone): string {
  switch (tone) {
    case 'danger':
      return 'border-[var(--danger)]/35 bg-[var(--danger)]/10 text-[var(--danger)]';
    case 'warn':
      return 'border-[var(--gold)]/35 bg-[var(--gold)]/10 text-[var(--text-primary)]';
    case 'info':
      return 'border-[var(--stroke-hi)] bg-[var(--soft)]/45 text-[var(--text-primary)]';
    default:
      return 'border-[var(--stroke)] bg-[var(--bg-root)]/40 text-[var(--text-dim)]';
  }
}

function toneBadgeClass(tone: HealthTone): string {
  switch (tone) {
    case 'danger':
      return 'bg-[var(--danger)]/15 text-[var(--danger)] border border-[var(--danger)]/35';
    case 'warn':
      return 'bg-[var(--gold)]/15 text-[var(--gold)] border border-[var(--gold)]/35';
    case 'info':
      return 'bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke-hi)]';
    default:
      return 'bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke)]';
  }
}

interface SourceHealthDetailsProps {
  health: SourceSyncHealth;
  historyCount?: number;
  summaryShown?: boolean;
}

export const SourceHealthDetails: React.FC<SourceHealthDetailsProps> = ({
  health,
  historyCount,
  summaryShown,
}) => {
  const info = describeSourceHealth(health);
  const sourceOkText = info.sourceOkClock
    ? `${info.sourceOkClock}${info.sourceOkRel ? `（${info.sourceOkRel}）` : ''}`
    : '未知（还没有获取到完整清单）';
  const observedClock = formatHealthClock(health.observed_at);
  const observedRel = formatHealthRelativeTime(health.observed_at);
  const importedClock = formatHealthClock(health.imported_at);
  const importedRel = formatHealthRelativeTime(health.imported_at);
  const nextClock = formatHealthClock(health.next_at);
  const retryClock = formatHealthClock(health.retry_at);
  const allowZeroNew = health.status === 'ok';
  const showNewCount = allowZeroNew && health.new_count != null;
  const showRepaired = Boolean(allowZeroNew && health.repaired_count && health.repaired_count > 0);
  const showUnresolved = Boolean(health.unresolved && health.unresolved > 0);
  const showVisible = health.visible_count !== null && health.visible_count !== undefined;
  const showHistory = typeof historyCount === 'number' && historyCount > 0;

  return (
    <div className="space-y-2 border-t border-[var(--stroke)]/70 pt-2 text-[11px] leading-relaxed text-[var(--text-dim)] tabular-nums">
      <div className="space-y-1">
        {!summaryShown && <p className="break-words text-[var(--text-primary)]">{info.summary}</p>}
        {info.nextStep && (
          <p className="break-words text-[var(--ink)]">下一步：{info.nextStep}</p>
        )}
      </div>

      <dl className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2 lg:grid-cols-3">
        <div className="flex items-baseline gap-1.5 min-w-0">
          <dt className="shrink-0 text-[var(--text-dim)]">来源更新：</dt>
          <dd className="min-w-0 break-words text-[var(--text-primary)]">{sourceOkText}</dd>
        </div>
        {observedClock && (
          <div className="flex items-baseline gap-1.5 min-w-0">
            <dt className="shrink-0 text-[var(--text-dim)]">上次检查：</dt>
            <dd className="min-w-0 break-words text-[var(--text-primary)]">
              {observedClock}{observedRel ? `（${observedRel}）` : ''}
            </dd>
          </div>
        )}
        {importedClock && (
          <div className="flex items-baseline gap-1.5 min-w-0">
            <dt className="shrink-0 text-[var(--text-dim)]">片库更新：</dt>
            <dd className="min-w-0 break-words text-[var(--text-primary)]">
              {importedClock}{importedRel ? `（${importedRel}）` : ''}
            </dd>
          </div>
        )}
        {nextClock && (
          <div className="flex items-baseline gap-1.5 min-w-0">
            <dt className="shrink-0 text-[var(--text-dim)]">下次检查：</dt>
            <dd className="min-w-0 break-words text-[var(--text-primary)]">
              {nextClock}{info.nextRel && info.nextRel !== nextClock ? `（${info.nextRel}）` : ''}
            </dd>
          </div>
        )}
        {retryClock && (
          <div className="flex items-baseline gap-1.5 min-w-0">
            <dt className="shrink-0 text-[var(--text-dim)]">可以重试：</dt>
            <dd className="min-w-0 break-words text-[var(--gold)]">
              {retryClock}{info.retryRel && info.retryRel !== retryClock ? `（${info.retryRel}）` : ''}
            </dd>
          </div>
        )}
        {health.has_snapshot !== null && health.has_snapshot !== undefined && (
          <div className="flex items-baseline gap-1.5 min-w-0">
            <dt className="shrink-0 text-[var(--text-dim)]">上次的清单：</dt>
            <dd className="min-w-0 break-words text-[var(--text-primary)]">
              {health.has_snapshot ? '已保留，原有作品不受影响' : '此前没有完整清单'}
            </dd>
          </div>
        )}
      </dl>

      {(showNewCount || showRepaired || showUnresolved || showVisible || showHistory) && (
        <div className="flex flex-wrap items-center gap-1.5">
          {showNewCount && (
            <span className="rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2 py-0.5 text-[var(--text-primary)]">
              {health.new_count === 0 ? '本次无新增' : `本轮新增 ${health.new_count} 部`}
            </span>
          )}
          {showRepaired && (
            <span className="rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2 py-0.5 text-[var(--text-primary)]">
              本次补齐或更新 {health.repaired_count} 部
            </span>
          )}
          {allowZeroNew && health.unchanged_count != null && health.unchanged_count > 0 && (
            <span className="rounded-full border border-[var(--stroke)] px-2 py-0.5">本轮未变化 {health.unchanged_count} 部</span>
          )}
          {health.held_link_count != null && health.held_link_count > 0 && (
            <span className="rounded-full border border-[var(--stroke)] px-2 py-0.5">暂不可用的链接 {health.held_link_count} 条</span>
          )}
          {showUnresolved && (
            <span className="rounded-full border border-[var(--gold)]/35 bg-[var(--gold)]/10 px-2 py-0.5 text-[var(--gold)]">
              待核对 {health.unresolved} 项
            </span>
          )}
          {showVisible && (
            <span className="rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2 py-0.5">
              {health.folded_count != null ? '常规列表' : '最近一次关联'} {health.visible_count} 部
            </span>
          )}
          {health.folded_count != null && health.folded_count > 0 && (
            <span className="rounded-full border border-[var(--stroke)] px-2 py-0.5">
              另有 {health.folded_count} 部在「已折叠合集」
            </span>
          )}
          {showHistory && (
            <span className="rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2 py-0.5">
              其中往期作品 {historyCount} 部
            </span>
          )}
        </div>
      )}
    </div>
  );
};

export interface FeedSyncStatusProps {
  feed: PoolIntakeFeed;
  otherIssueFeeds?: PoolIntakeFeed[];
  onSelectFeed?: (feedKey: string, label: string) => void;
  onOpenUnresolved?: () => void;
  onCheckStatus?: () => void;
  checkingStatus?: boolean;
  onSyncNow?: (feed: PoolIntakeFeed) => void;
  syncing?: boolean;
  onToggleSchedule?: (feed: PoolIntakeFeed) => void;
  scheduleBusy?: boolean;
  resetKey?: string;
}

export const FeedSyncStatus: React.FC<FeedSyncStatusProps> = ({
  feed,
  otherIssueFeeds = [],
  onSelectFeed,
  onOpenUnresolved,
  onCheckStatus,
  checkingStatus = false,
  onSyncNow,
  syncing = false,
  onToggleSchedule,
  scheduleBusy = false,
  resetKey = '',
}) => {
  const [detailsOpen, setDetailsOpen] = useState(false);

  useEffect(() => {
    setDetailsOpen(false);
  }, [resetKey, feed.key]);

  const sync = feed.sync;
  if (!sync) return null;

  const feedLabel = sanitizeSourceLabel(feed.label) || '订阅来源';
  const health = normalizeSourceHealth(sync.health);
  const schedTxt = formatFeedScheduleLabel(sync.schedule_mode, sync.sla_minutes);
  const historyCount = typeof feed.history_count === 'number' && feed.history_count > 0 ? Math.trunc(feed.history_count) : 0;

  // Determine tone and concise first-screen summary
  let tone: HealthTone = 'ok';
  let statusBadge = '';
  let mainParts: string[] = [];
  let inlineNextStep = '';
  let isAbnormal = false;

  if (health) {
    const info = describeSourceHealth(health);
    tone = info.tone;
    isAbnormal = health.status !== 'ok';
    if (isAbnormal) {
      statusBadge = info.statusLabel;
      mainParts = [info.summary];
      if (info.sourceOkRel && !info.summary.includes(info.sourceOkRel) && !/上次成功/.test(info.summary)) {
        mainParts.push(`来源更新：${info.sourceOkRel}`);
      }
      if (health.unresolved && health.unresolved > 0) {
        mainParts.push(`待核对 ${health.unresolved} 项`);
      }
      inlineNextStep = info.nextStep;
    } else {
      const okTime = info.sourceOkClock
        ? `来源更新：${info.sourceOkClock}${info.sourceOkRel ? `（${info.sourceOkRel}）` : ''}`
        : '还没有获取到完整清单';
      mainParts.push(okTime);
      const serverMsg = sanitizeHealthText(health.message);
      if (serverMsg) {
        mainParts.push(serverMsg);
      }
      if (health.new_count !== null && health.new_count !== undefined && !/新增|无新/.test(serverMsg)) {
        mainParts.push(health.new_count > 0 ? `新增 ${health.new_count} 部` : '本次无新增');
      }
      if (health.repaired_count && health.repaired_count > 0 && !/补齐/.test(serverMsg)) {
        mainParts.push(`补齐 ${health.repaired_count} 部`);
      }
      if (health.unresolved && health.unresolved > 0 && !/待核对/.test(serverMsg)) {
        mainParts.push(`待核对 ${health.unresolved} 项`);
      }
      if (info.nextRel) {
        mainParts.push(`下次检查：${info.nextRel}`);
      }
    }
  } else {
    // 无 health 时的准确兼容展示：绝不把 last_seen 或 last_sync_at 冒充源站成功。
    const safeErr = sanitizeHealthText(sync.last_error);
    const continuing = isContinuingSync(sync);
    const hasErr = !continuing && (Boolean(sync.last_error) || sync.last_status === 'error' || sync.last_status === 'failed');
    const lastOkClock = formatHealthClock(sync.last_ok_at);
    const lastOkRel = formatHealthRelativeTime(sync.last_ok_at);
    const lastSyncClock = formatHealthClock(sync.last_sync_at);
    const lastSyncRel = formatHealthRelativeTime(sync.last_sync_at);
    const lastSeenClock = formatHealthClock(feed.last_seen);
    const lastSeenRel = formatHealthRelativeTime(feed.last_seen);
    const safeSummary = sanitizeHealthText(sync.last_summary);
    const legacyStale = sync.kind === 'plugin_job' && !hasErr && !continuing && Boolean(sync.last_ok_at) && isFeedLegacyStale(sync.last_ok_at, sync.sla_minutes);

    if (continuing) {
      tone = 'info';
      isAbnormal = false;
      statusBadge = '分批续查中';
      mainParts.push(safeErr || '仍有较早的作品未查完，系统会自动继续检查');
      if (lastOkClock) {
        mainParts.push(`上次同步：${lastOkClock}（${lastOkRel}）`);
      }
    } else if (hasErr) {
      tone = 'danger';
      isAbnormal = true;
      statusBadge = '同步异常';
      mainParts.push(safeErr || '上次同步未完成，原有作品已保留');
      if (lastOkClock) {
        mainParts.push(`上次成功：${lastOkClock}（${lastOkRel}）`);
      }
    } else if (lastOkClock) {
      tone = legacyStale ? 'warn' : 'ok';
      isAbnormal = legacyStale;
      if (legacyStale) statusBadge = '较久未更新';
      mainParts.push(`上次同步成功：${lastOkClock}（${lastOkRel}）`);
      if (safeSummary) mainParts.push(safeSummary);
    } else if (lastSyncClock) {
      mainParts.push(`最近检查：${lastSyncClock}（${lastSyncRel}）`);
      if (safeSummary) mainParts.push(safeSummary);
    } else if (lastSeenClock) {
      mainParts.push(`最近记录：${lastSeenClock}（${lastSeenRel}）`);
    } else {
      mainParts.push('尚未同步过');
    }
  }

  const hasDetails = Boolean(
    health ||
    otherIssueFeeds.length > 0 ||
    historyCount > 0 ||
    sync.last_ok_at ||
    sync.last_sync_at ||
    sync.last_error,
  );
  const showTopCheckBtn = Boolean(onCheckStatus && isAbnormal);
  const actionsDisabled = syncing || checkingStatus || scheduleBusy;

  return (
    <div
      role={tone === 'danger' ? 'alert' : 'status'}
      className={`space-y-2 rounded-2xl border px-3 py-2 text-xs ${toneBoxClass(tone)}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 grow basis-72 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="max-w-full break-words font-medium text-[var(--text-primary)]">{feedLabel}</span>
          {statusBadge && (
            <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${toneBadgeClass(tone)}`}>
              {tone === 'danger' || tone === 'warn' ? <AlertCircle className="size-3 shrink-0" /> : null}
              {statusBadge}
            </span>
          )}
          <span className="min-w-0 break-words leading-5">
            {mainParts.map((part) => part.replace(/。$/, '')).join(' · ')}
          </span>
          {historyCount > 0 && (
            <span
              className="rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2 py-0.5 text-[11px] text-[var(--text-dim)] tabular-nums"
              title="往期作品会单独列出"
            >
              历史补齐 {historyCount} 部
            </span>
          )}
          {otherIssueFeeds.length > 0 && (
            <button
              type="button"
              onClick={() => setDetailsOpen(true)}
              className="cursor-pointer rounded-full border border-[var(--gold)]/35 bg-[var(--gold)]/10 px-2 py-0.5 text-[11px] font-medium text-[var(--gold)] hover:bg-[var(--gold)]/20"
            >
              另有 {otherIssueFeeds.length} 个来源需关注
            </button>
          )}
          {health?.unresolved && health.unresolved > 0 && onOpenUnresolved ? (
            <button
              type="button"
              onClick={onOpenUnresolved}
              className="cursor-pointer text-[11px] font-medium text-[var(--ink)] hover:underline"
            >
              查看待核对
            </button>
          ) : null}
        </div>

        <div className="flex min-w-0 max-w-full flex-wrap items-center gap-1.5 [&>button]:min-h-8">
          {schedTxt && (
            sync.can_configure && onToggleSchedule ? (
              <button
                type="button"
                disabled={actionsDisabled}
                title={sync.schedule_mode === 'immediate' ? '点击改为仅夜间同步' : '点击改为全天按周期同步'}
                onClick={() => onToggleSchedule(feed)}
                className={`cursor-pointer rounded-full border px-2 py-0.5 text-[11px] transition-colors disabled:opacity-50 ${
                  sync.schedule_mode === 'immediate'
                    ? 'border-[var(--ink)]/35 bg-[var(--soft)]/60 text-[var(--ink)]'
                    : 'border-[var(--gold)]/40 bg-[var(--gold)]/12 text-[var(--gold)] hover:bg-[var(--gold)]/20'
                }`}
              >
                {schedTxt}
              </button>
            ) : (
              <span className="rounded-full border border-[var(--stroke)] px-2 py-0.5 text-[11px] text-[var(--text-dim)]">
                {schedTxt}
              </span>
            )
          )}
          {showTopCheckBtn && onCheckStatus && (
            <button
              type="button"
              disabled={actionsDisabled}
              onClick={onCheckStatus}
              className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-[var(--stroke-hi)] bg-[var(--bg-root)]/60 px-2.5 py-0.5 text-[11px] font-medium text-[var(--text-primary)] hover:border-[var(--ink)] hover:text-[var(--ink)] disabled:opacity-50"
            >
              <RefreshCw className={`size-3 ${checkingStatus ? 'animate-spin' : ''}`} />
              {checkingStatus ? '核对中…' : '核对状态'}
            </button>
          )}
          {sync.can_sync && onSyncNow && (
            <button
              type="button"
              disabled={actionsDisabled}
              onClick={() => onSyncNow(feed)}
              className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-[var(--stroke-hi)] bg-[var(--bg-root)]/60 px-2.5 py-0.5 text-[11px] font-medium text-[var(--ink)] hover:border-[var(--ink)] hover:bg-[var(--soft)]/50 disabled:opacity-50"
            >
              <RefreshCw className={`size-3 ${syncing ? 'animate-spin' : ''}`} />
              {syncing ? '同步中…' : health?.status === 'verification_required' ? '验证后同步' : '立即同步'}
            </button>
          )}
          {hasDetails && (
            <button
              type="button"
              aria-expanded={detailsOpen}
              onClick={() => setDetailsOpen((v) => !v)}
              className="inline-flex cursor-pointer items-center gap-0.5 rounded-full border border-[var(--stroke)] bg-[var(--bg-root)]/45 px-2 py-0.5 text-[11px] text-[var(--text-dim)] hover:text-[var(--text-primary)]"
            >
              <span>{detailsOpen ? '收起详情' : '详情'}</span>
              <ChevronDown className={`size-3 transition-transform ${detailsOpen ? 'rotate-180' : ''}`} />
            </button>
          )}
        </div>
      </div>

      {inlineNextStep && !detailsOpen && (
        <p className="break-words text-[11px] leading-relaxed text-[var(--text-primary)]">
          下一步：{inlineNextStep}
        </p>
      )}

      {detailsOpen && (
        <div className="space-y-2">
          {health ? (
            <SourceHealthDetails
              health={health}
              historyCount={historyCount}
              summaryShown
            />
          ) : (
            <div className="space-y-1.5 border-t border-[var(--stroke)]/70 pt-2 text-[11px] text-[var(--text-dim)] tabular-nums">
              <dl className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2 lg:grid-cols-3">
                <div className="flex items-baseline gap-1.5">
                  <dt className="shrink-0">上次同步成功：</dt>
                  <dd className="text-[var(--text-primary)]">{formatHealthClock(sync.last_ok_at) || '未知'}</dd>
                </div>
                {sync.last_sync_at && (
                  <div className="flex items-baseline gap-1.5">
                    <dt className="shrink-0">最近检查时间：</dt>
                    <dd className="text-[var(--text-primary)]">{formatHealthClock(sync.last_sync_at)}</dd>
                  </div>
                )}
                {feed.last_seen && (
                  <div className="flex items-baseline gap-1.5">
                    <dt className="shrink-0">最近入库记录：</dt>
                    <dd className="text-[var(--text-primary)]">{formatHealthClock(feed.last_seen)}</dd>
                  </div>
                )}
              </dl>
              {historyCount > 0 && (
                <p>往期补齐 {historyCount} 部</p>
              )}
            </div>
          )}

          {otherIssueFeeds.length > 0 && (
            <div className="space-y-1.5 border-t border-[var(--stroke)]/70 pt-2 text-[11px]">
              <div className="font-medium text-[var(--text-primary)]">
                其他需关注来源（{otherIssueFeeds.length}）
              </div>
              <ul className="space-y-1">
                {otherIssueFeeds.map((other) => {
                  const otherLabel = sanitizeSourceLabel(other.label) || '订阅来源';
                  const otherHealth = normalizeSourceHealth(other.sync?.health);
                  const otherDesc = otherHealth
                    ? describeSourceHealth(otherHealth)
                    : null;
                  const otherText = otherDesc
                    ? `${otherDesc.statusLabel} · ${otherDesc.summary}`
                    : (sanitizeHealthText(other.sync?.last_error) || '来源状态异常');
                  return (
                    <li
                      key={other.key}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[var(--bg-root)]/45 px-2.5 py-1.5 text-[var(--text-dim)]"
                    >
                      <span className="min-w-0 flex-1 break-words">
                        <strong className="font-medium text-[var(--text-primary)]">{otherLabel}</strong>
                        <span className="mx-1.5">·</span>
                        <span>{otherText}</span>
                      </span>
                      {onSelectFeed && (
                        <button
                          type="button"
                          onClick={() => onSelectFeed(other.key, otherLabel)}
                          className="shrink-0 cursor-pointer font-medium text-[var(--ink)] hover:underline"
                        >
                          查看此来源
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}

          {onCheckStatus && !showTopCheckBtn && (
            <div className="flex justify-end pt-0.5">
              <button
                type="button"
                disabled={actionsDisabled}
                onClick={onCheckStatus}
                className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-[var(--ink)] hover:underline disabled:opacity-50"
              >
                <RefreshCw className={`size-3 ${checkingStatus ? 'animate-spin' : ''}`} />
                {checkingStatus ? '正在核对状态…' : '核对状态'}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export interface CaretakerJobHealthRowProps {
  job: CaretakerJob;
  hidePersonalAlerts?: boolean;
}

export const CaretakerJobHealthRow: React.FC<CaretakerJobHealthRowProps> = ({
  job,
  hidePersonalAlerts = false,
}) => {
  const [open, setOpen] = useState(false);
  const health = normalizeSourceHealth(job.health);

  if (health) {
    const info = describeSourceHealth(health);
    const abnormal = health.status !== 'ok';
    if (hidePersonalAlerts && abnormal) {
      return (
        <p className="text-xs text-[var(--text-dim)]">
          当前状态需关注（隐私模式已隐藏具体来源提醒）
        </p>
      );
    }
    const serverMsg = sanitizeHealthText(health.message);
    const okParts = !abnormal
      ? [
          info.sourceOkClock ? `来源更新 ${info.sourceOkClock}` : '还没有获取到完整清单',
          serverMsg,
          health.new_count !== null && health.new_count !== undefined && !/新增|无新/.test(serverMsg)
            ? (health.new_count > 0 ? `新增 ${health.new_count} 部` : '本次无新增')
            : '',
          health.repaired_count && health.repaired_count > 0 && !/补齐/.test(serverMsg)
            ? `补齐 ${health.repaired_count} 部`
            : '',
          health.unresolved && health.unresolved > 0 && !/待核对/.test(serverMsg)
            ? `待核对 ${health.unresolved} 项`
            : '',
        ].filter(Boolean)
      : [info.summary];
    return (
      <div className="space-y-1.5 text-xs">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${toneBadgeClass(info.tone)}`}>
            {abnormal ? <AlertCircle className="size-3 shrink-0" /> : <CheckCircle2 className="size-3 shrink-0" />}
            {info.statusLabel}
          </span>
          <span className={`min-w-0 break-words ${abnormal && info.tone === 'danger' ? 'text-[var(--danger)]' : 'text-[var(--text-dim)]'}`}>
            {okParts.join(' · ')}
          </span>
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
            className="inline-flex cursor-pointer items-center gap-0.5 text-[11px] text-[var(--ink)] hover:underline"
          >
            <span>{open ? '收起详情' : '详情'}</span>
            <ChevronDown className={`size-3 transition-transform ${open ? 'rotate-180' : ''}`} />
          </button>
        </div>
        {abnormal && info.nextStep && !open && (
          <p className="break-words text-[11px] text-[var(--ink)]">下一步：{info.nextStep}</p>
        )}
        {open && (
          <SourceHealthDetails health={health} summaryShown />
        )}
      </div>
    );
  }

  // 无 health 时的兼容渲染：明确区分运行记录与异常
  const runClock = formatHealthClock(job.last_run_at);
  const safeErr = sanitizeHealthText(job.last_error);
  const safeSummary = sanitizeHealthText(job.last_summary);
  const hasErr = Boolean(job.last_error) || job.status === 'error' || job.status === 'failed';
  if (hasErr) {
    if (hidePersonalAlerts) {
      return <p className="text-xs text-[var(--text-dim)]">最近运行异常（隐私模式已隐藏详情）</p>;
    }
    return (
      <p className="text-xs text-[var(--danger)] break-words">
        {runClock && <time className="mr-2 text-[var(--text-dim)]" dateTime={job.last_run_at}>上次运行 {runClock}</time>}
        {safeErr || '上次运行未完成，请核对状态'}
      </p>
    );
  }
  if (!safeSummary && !runClock) return null;
  return (
    <p className="text-xs text-[var(--text-dim)] break-words">
      {runClock && <time className="mr-2" dateTime={job.last_run_at}>上次运行 {runClock}</time>}
      {safeSummary}
    </p>
  );
};

export interface CaretakerHealthAlertsProps {
  jobs: CaretakerJob[];
  diagnosticsFor: (jobId: string) => React.ReactNode;
  runningJobId: string;
  checkingStatus: boolean;
  onCheckStatus: () => void;
  onRunJob: (jobId: string, name: string) => void;
}

export const CaretakerHealthAlerts: React.FC<CaretakerHealthAlertsProps> = ({
  jobs,
  diagnosticsFor,
  runningJobId,
  checkingStatus,
  onCheckStatus,
  onRunJob,
}) => {
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  if (!jobs.length) return null;

  const hasDanger = jobs.some((j) => {
    const h = normalizeSourceHealth(j.health);
    return h ? getHealthTone(h.status) === 'danger' : true;
  });

  return (
    <div
      role="alert"
      className={`glass-card p-5 space-y-3 ${hasDanger ? 'border-[var(--danger)]/35' : 'border-[var(--gold)]/35'}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <AlertCircle className={`w-4 h-4 shrink-0 ${hasDanger ? 'text-[var(--danger)]' : 'text-[var(--gold)]'}`} />
          <h3 className="text-sm font-bold text-white">来源与同步提醒</h3>
          <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium tabular-nums ${
            hasDanger ? 'bg-[var(--danger)]/15 text-[var(--danger)]' : 'bg-[var(--gold)]/15 text-[var(--gold)]'
          }`}>
            {jobs.length} 项
          </span>
        </div>
        <GlassCapsule size="sm" disabled={checkingStatus || Boolean(runningJobId)} onClick={onCheckStatus}>
          <RefreshCw className={`w-3.5 h-3.5 ${checkingStatus ? 'animate-spin' : ''}`} />
          {checkingStatus ? '核对中…' : '核对状态'}
        </GlassCapsule>
      </div>

      <div className="space-y-2.5">
        {jobs.map((job) => {
          const health = normalizeSourceHealth(job.health);
          const info = health ? describeSourceHealth(health) : null;
          const tone: HealthTone = info ? info.tone : 'danger';
          const isOpen = Boolean(expandedIds[job.job_id]);
          const external = job.category === 'external';
          const canRun = job.can_run ?? !external;
          const fallbackErr = sanitizeHealthText(job.last_error) || sanitizeHealthText(job.fix_hint) || '上次任务未完成，原有数据已保留，请核对状态。';

          return (
            <div key={job.job_id} className={`rounded-2xl border p-3.5 space-y-2 text-xs ${toneBoxClass(tone)}`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <span className="font-semibold text-white break-words">{job.name}</span>
                  <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${toneBadgeClass(tone)}`}>
                    {info ? info.statusLabel : '任务异常'}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {canRun && (
                    <GlassCapsule
                      size="sm"
                      disabled={Boolean(runningJobId) || checkingStatus}
                      onClick={() => onRunJob(job.job_id, job.name)}
                    >
                      {runningJobId === job.job_id ? '运行中…' : job.run_label || '运行一次'}
                    </GlassCapsule>
                  )}
                  {health && (
                    <GlassCapsule
                      size="sm"
                      aria-expanded={isOpen}
                      onClick={() => setExpandedIds((prev) => ({ ...prev, [job.job_id]: !prev[job.job_id] }))}
                    >
                      {isOpen ? '收起详情' : '详情'}
                      <ChevronDown className={`w-3 h-3 transition-transform ${isOpen ? 'rotate-180' : ''}`} />
                    </GlassCapsule>
                  )}
                </div>
              </div>

              <div className="space-y-1 text-[var(--text-primary)]">
                <p className="break-words leading-relaxed">{info ? info.summary : fallbackErr}</p>
                {info?.nextStep && !isOpen && (
                  <p className="break-words text-[11px] text-[var(--ink)]">下一步：{info.nextStep}</p>
                )}
                {!info && job.fix_hint && sanitizeHealthText(job.fix_hint) && (
                  <p className="break-words text-[11px] text-[var(--ink)]">下一步：{sanitizeHealthText(job.fix_hint)}</p>
                )}
              </div>

              {health && isOpen && (
                <>
                  <SourceHealthDetails health={health} summaryShown />
                  {diagnosticsFor(job.job_id)}
                </>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};
