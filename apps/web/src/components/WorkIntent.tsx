import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, ChevronDown, ExternalLink, RefreshCw } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatPoolReleaseDate } from '@/components/PoolReview';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface WorkIntentProps {
  placement?: 'summary' | 'hidden-owned' | 'files';
  onManage?: () => void;
  itemId: number;
  onOpenVersion?: (sourceId: number) => void;
}

export interface WorkIntentTarget {
  require_local: boolean;
  min_resolution: 0 | 720 | 1080 | 2160;
  subtitled: boolean;
}

export interface WorkIntentJob {
  task_id: string | number;
  state: string;
  provider?: string;
  progress?: number | string | null;
  target_mark?: string;
}

interface WorkIntentData {
  id: number | null;
  canonical_key: string;
  state: string;
  release_date?: string;
  owned: boolean;
  target_met: boolean;
  target_online: boolean;
  is_online?: boolean;
  has_local?: boolean;
  local_online?: boolean;
  cloud_only?: boolean;
  matched_source_id?: number | null;
  wait_target?: WorkIntentTarget | null;
  can_revert?: boolean;
  work?: {
    revision: string;
    stage?: string;
    status_label?: string;
    progress_label?: string;
    resource_count?: number;
    marks?: string[];
    new_marks?: string[];
    jobs?: WorkIntentJob[];
    can_revert?: boolean;
  } | null;
  review?: {
    origins?: string[];
    reasons?: string[];
    notes?: string[];
  } | null;
}

type WorkIntentDecision = 'want' | 'cancel' | 'defer' | 'tombstone' | 'revert';

const RAW_URI_RE = /(?:magnet:|ed2k:|https?:\/\/|ftp:\/\/|thunder:\/\/|urn:btih:|xt=urn:btih:)\S*/gi;
const READ_ONLY_STAGES = new Set(['queued', 'verify', 'uncertain', 'ignored']);

const ORIGIN_LABELS: Record<string, string> = {
  actor_radar: '雷达发现',
  userscript: '浏览器导入',
  userscript_import: '浏览器导入',
  rss: '订阅追更',
  rss_forum: '订阅追更',
  '@history': '历史批量',
  javdb_watchlist: 'JavDB 想看',
  manual_mcp: '手动添加',
  creator_clue: '网黄动态',
  creator_sniff: '网黄动态',
  private_sidecar: '订阅追更',
};

const READ_ONLY_STAGE_TEXT: Record<string, string> = {
  queued: '原任务排队中，暂不可重复选择或提交。',
  verify: '存在待核对记录，请先核实后再处理。',
  uncertain: '原状态尚待确认，暂不可重复提交。',
  ignored: '此条目曾按原规则忽略，暂不可重复提交。',
};

const MIN_RES_OPTIONS: ReadonlyArray<[WorkIntentTarget['min_resolution'], string]> = [
  [0, '画质不限'],
  [720, '至少 720p'],
  [1080, '至少 1080p'],
  [2160, '至少 4K'],
];

function sanitizeText(raw?: unknown): string {
  return String(raw || '').replace(RAW_URI_RE, '').replace(/\s+/g, ' ').trim();
}

function dedupeTexts(list?: ReadonlyArray<unknown> | null): string[] {
  if (!Array.isArray(list)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of list) {
    const clean = sanitizeText(item);
    if (!clean) continue;
    const key = clean.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(clean);
    }
  }
  return out;
}

function formatOriginLabel(raw: string): string {
  const clean = sanitizeText(raw);
  if (!clean) return '';
  if (Object.hasOwn(ORIGIN_LABELS, clean)) return ORIGIN_LABELS[clean];
  if (/旁挂|订阅源聚合|sidecar/i.test(clean)) return '订阅追更';
  return clean.startsWith('custom:') ? clean.slice(7) : clean;
}

function normalizeTarget(t?: WorkIntentTarget | null): WorkIntentTarget {
  return {
    require_local: Boolean(t?.require_local),
    min_resolution:
      t?.min_resolution === 720 || t?.min_resolution === 1080 || t?.min_resolution === 2160
        ? t.min_resolution
        : 0,
    subtitled: Boolean(t?.subtitled),
  };
}

function hasAnyTarget(t?: WorkIntentTarget | null): boolean {
  return Boolean(t && (t.require_local || t.min_resolution > 0 || t.subtitled));
}

function targetsEqual(a: WorkIntentTarget, b: WorkIntentTarget): boolean {
  return a.require_local === b.require_local && a.min_resolution === b.min_resolution && a.subtitled === b.subtitled;
}

function formatTargetSummary(t?: WorkIntentTarget | null): string {
  if (!t) return '';
  return [
    t.require_local ? '本地' : '',
    t.min_resolution === 2160 ? '4K+' : t.min_resolution === 1080 ? '1080p+' : t.min_resolution === 720 ? '720p+' : '',
    t.subtitled ? '中字' : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

function formatJobState(state: string): { label: string; tone: string; needsReview: boolean } {
  const s = sanitizeText(state).toLowerCase();
  if (s === 'queued' || s === 'pending' || s === 'waiting') {
    return { label: '排队中', tone: 'bg-[var(--stroke)] text-[var(--text-dim)]', needsReview: false };
  }
  if (s === 'running' || s === 'downloading' || s === 'active' || s === 'sending') {
    return { label: '进行中', tone: 'bg-[var(--soft)] text-[var(--ink)]', needsReview: false };
  }
  if (s === 'completed' || s === 'done' || s === 'succeeded' || s === 'sent') {
    return { label: '已完成', tone: 'bg-[var(--soft)] text-[var(--ink)]', needsReview: false };
  }
  if (s === 'verify' || s === 'review' || s === 'needs_review' || s === 'unknown' || s === 'uncertain') {
    return { label: '待核实', tone: 'bg-[var(--gold)]/15 text-[var(--gold)]', needsReview: true };
  }
  if (s === 'failed' || s === 'error') {
    return { label: '失败', tone: 'bg-[var(--danger)]/15 text-[var(--danger)]', needsReview: true };
  }
  if (s === 'paused') {
    return { label: '已暂停', tone: 'bg-[var(--gold)]/15 text-[var(--gold)]', needsReview: false };
  }
  if (s === 'cancelled' || s === 'canceled') {
    return { label: '已取消', tone: 'bg-[var(--stroke)] text-[var(--text-faint)]', needsReview: false };
  }
  return { label: sanitizeText(state) || '处理中', tone: 'bg-[var(--stroke)] text-[var(--text-dim)]', needsReview: false };
}

function formatJobProgress(progress?: number | string | null): string {
  if (typeof progress === 'number' && Number.isFinite(progress)) {
    const pct = progress > 0 && progress <= 1 ? Math.round(progress * 100) : Math.round(progress);
    return `${Math.max(0, Math.min(100, pct))}%`;
  }
  const clean = sanitizeText(progress);
  return clean ? clean.slice(0, 16) : '';
}

function getHttpStatus(err: unknown): number {
  if (!err || typeof err !== 'object') return 0;
  const rec = err as { status?: unknown; statusCode?: unknown; response?: { status?: unknown }; message?: unknown };
  const direct = Number(rec.status ?? rec.statusCode ?? rec.response?.status ?? 0);
  if (Number.isFinite(direct) && direct > 0) return direct;
  const msg = typeof rec.message === 'string' ? rec.message : '';
  const m = msg.match(/\b(400|401|403|404|405|409|501)\b/);
  return m ? Number(m[1]) : 0;
}

function isUnsupportedEndpointError(err: unknown): boolean {
  const status = getHttpStatus(err);
  if (status === 404 || status === 405 || status === 501 || status === 401 || status === 403) return true;
  if (err instanceof Error && /not found|404|unsupported/i.test(err.message)) return true;
  return false;
}

function formatChoiceError(err: unknown): { message: string; shouldRefresh: boolean } {
  const status = getHttpStatus(err);
  const rawMsg = err instanceof Error ? sanitizeText(err.message) : '';
  const safeChinese = /[\u4e00-\u9fff]/.test(rawMsg) && rawMsg.length <= 80 ? rawMsg : '';
  if (status === 409) {
    return { message: safeChinese || '作品状态已变化，已为你刷新最新记录。', shouldRefresh: true };
  }
  if (status === 400) {
    return { message: safeChinese || '当前选择已失效或条件不合法，已刷新状态，请核对后重试。', shouldRefresh: true };
  }
  return { message: safeChinese || '提交未成功，已保留当前选择，请稍后重试。', shouldRefresh: false };
}

export const WorkIntent: React.FC<WorkIntentProps> = ({ itemId, onOpenVersion, placement, onManage }) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { authUser, transportCfg, bossMode, connected, pushToast } = useApp();

  const validItemId = Number.isSafeInteger(itemId) && itemId > 0;
  const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
  const enabled = Boolean(authUser) && !transport.isDemoMode() && connected !== false && !bossMode && validItemId;

  const accountKeyRef = useRef(accountKey);
  accountKeyRef.current = accountKey;
  const prevAccountKeyRef = useRef(accountKey);
  const choiceReqRef = useRef(0);
  const postAbortRef = useRef<AbortController | null>(null);

  const [targetOpen, setTargetOpen] = useState(false);
  const [draftTarget, setDraftTarget] = useState<WorkIntentTarget>(() => normalizeTarget());
  const [submitting, setSubmitting] = useState<WorkIntentDecision | null>(null);
  const [localError, setLocalError] = useState('');

  const { data, isError, error, refetch } = useQuery<WorkIntentData>({
    queryKey: ['work-intent', accountKey, itemId],
    queryFn: ({ signal }) =>
      transport.request<WorkIntentData>(`/api/v1/pool/library/${itemId}`, { signal }),
    enabled,
    retry: false,
    staleTime: 15_000,
  });

  // 切换账号、登出或切换作品时，立即中止在途提交并回收旧账号缓存与表单状态。
  useEffect(() => {
    const prevKey = prevAccountKeyRef.current;
    prevAccountKeyRef.current = accountKey;
    choiceReqRef.current += 1;
    postAbortRef.current?.abort();
    postAbortRef.current = null;
    setSubmitting(null);
    setTargetOpen(false);
    setLocalError('');
    setDraftTarget(normalizeTarget());
    if (prevKey !== accountKey && prevKey !== 'anon') {
      qc.removeQueries({ queryKey: ['work-intent', prevKey] });
    }
  }, [accountKey, itemId, qc]);

  useEffect(() => {
    if (!bossMode && authUser) return;
    choiceReqRef.current += 1;
    postAbortRef.current?.abort();
    postAbortRef.current = null;
    setSubmitting(null);
    setTargetOpen(false);
    setLocalError('');
  }, [bossMode, authUser]);

  useEffect(() => () => {
    choiceReqRef.current += 1;
    postAbortRef.current?.abort();
  }, []);

  // 仅在编辑面板未打开时同步服务端目标条件，避免失败或刷新时清空用户已选条件。
  useEffect(() => {
    if (targetOpen || !data) return;
    setDraftTarget(normalizeTarget(data.wait_target));
  }, [data, targetOpen]);

  if (!enabled) return null;
  if (isError) {
    if (isUnsupportedEndpointError(error)) return null;
    return null;
  }
  if (!data) return null;

  const work = data.work ?? null;
  const stage = sanitizeText(work?.stage).toLowerCase();
  const isReadOnlyStage = READ_ONLY_STAGES.has(stage);
  const isTombstoned = data.state === 'tombstoned' || data.state === 'ignored';
  const isWanted = data.state === 'wanted';
  const isDeferred = data.state === 'deferred';
  const isFulfilled = data.state === 'fulfilled' || data.state === 'owned_sufficient';
  const isUntracked = data.id === null && data.state === 'untracked';

  const savedTarget = normalizeTarget(data.wait_target);
  const hasSavedTarget = hasAnyTarget(savedTarget);
  const savedTargetText = formatTargetSummary(savedTarget);
  const draftTargetText = formatTargetSummary(draftTarget);
  const targetDirty = targetOpen && !targetsEqual(draftTarget, savedTarget);

  const origins = dedupeTexts((data.review?.origins ?? []).map(formatOriginLabel));
  const reasons = dedupeTexts(data.review?.reasons);
  const notes = dedupeTexts(data.review?.notes);
  const hasClues = origins.length > 0 || reasons.length > 0 || notes.length > 0;

  const jobs = Array.isArray(work?.jobs) ? work.jobs : [];
  const hasJobs = jobs.length > 0;
  const hasReviewJob = jobs.some((j) => formatJobState(j.state).needsReview);

  const statusLabel = sanitizeText(work?.status_label);
  const progressLabel = sanitizeText(work?.progress_label);
  const marks = dedupeTexts([...(work?.new_marks ?? []), ...(work?.marks ?? [])]).slice(0, 3);
  const resourceCount = typeof work?.resource_count === 'number' && work.resource_count > 0 ? work.resource_count : 0;
  const releaseInfo = formatPoolReleaseDate(data.release_date);

  const matchedSourceId =
    typeof data.matched_source_id === 'number' && Number.isSafeInteger(data.matched_source_id) && data.matched_source_id > 0
      ? data.matched_source_id
      : 0;
  const canJumpMatchedVersion = Boolean(
    data.target_met && data.target_online !== false && matchedSourceId > 0 && onOpenVersion,
  );
  const targetArrivedOffline = Boolean(data.target_met && data.target_online === false);

  const serverCanRevert = Boolean(data.can_revert === true || work?.can_revert === true);
  const canRevert = Boolean(
    data.id !== null && data.id > 0 && serverCanRevert && !targetDirty && !isReadOnlyStage,
  );

  // 普通有片源、不在等版本且无订阅线索/任务时，只给克制的「等其他版本」按需入口，不重复罗列基本信息。
  const isMinimalOwned =
    isUntracked &&
    data.owned &&
    !hasSavedTarget &&
    !hasClues &&
    !hasJobs &&
    !isReadOnlyStage &&
    !isTombstoned &&
    !isWanted &&
    !isDeferred &&
    !resourceCount &&
    !progressLabel;

  const submitChoice = async (decision: WorkIntentDecision, target?: WorkIntentTarget) => {
    if (submitting || isReadOnlyStage || !enabled) return;
    if (decision === 'revert' && !canRevert) return;

    const reqId = ++choiceReqRef.current;
    const reqAccount = accountKeyRef.current;
    postAbortRef.current?.abort();
    const ctrl = new AbortController();
    postAbortRef.current = ctrl;
    setSubmitting(decision);
    setLocalError('');

    const body: Record<string, unknown> = {
      decision,
      revision: work?.revision ?? '',
    };
    if (target) body.target = target;

    try {
      const res = await transport.request<{ ok?: boolean; revision?: string }>(
        `/api/v1/pool/library/${itemId}/choice`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
          signal: ctrl.signal,
        },
      );
      if (ctrl.signal.aborted || choiceReqRef.current !== reqId || accountKeyRef.current !== reqAccount) return;
      if (res && res.ok === false) {
        setLocalError('状态已变化，已为你刷新最新记录。');
        void refetch();
        return;
      }
      setTargetOpen(false);
      const toastMsg =
        decision === 'want'
          ? target
            ? '已保存等待版本条件（仅记录目标，不会启动下载）'
            : '已加入想看（仅表达获取目标，不会启动下载）'
          : decision === 'cancel'
            ? '已取消想看（保留档案，不影响已有下载）'
            : decision === 'defer'
              ? '已设为稍后决定'
              : decision === 'tombstone'
                ? '已跳过（可在跳过历史恢复）'
                : '已撤销上次选择';
      pushToast(toastMsg, decision === 'want' ? 'accent' : 'info');
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['work-intent', reqAccount, itemId] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-items'] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-channels'] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-summary'] }),
        qc.invalidateQueries({ queryKey: ['v1-pool-tombstones'] }),
        qc.invalidateQueries({ queryKey: ['radar'] }),
      ]);
    } catch (err) {
      if (ctrl.signal.aborted || choiceReqRef.current !== reqId || accountKeyRef.current !== reqAccount) return;
      const { message, shouldRefresh } = formatChoiceError(err);
      setLocalError(message);
      pushToast(message, 'danger');
      if (shouldRefresh) {
        void refetch();
      }
    } finally {
      if (postAbortRef.current === ctrl) postAbortRef.current = null;
      if (choiceReqRef.current === reqId && accountKeyRef.current === reqAccount) {
        setSubmitting(null);
      }
    }
  };

  const openPicksResource = () => {
    const key = sanitizeText(data.canonical_key);
    navigate(key ? `/library/picks?state=all&key=${encodeURIComponent(key)}` : '/library/picks?state=all');
  };

  const toggleTargetPanel = () => {
    if (isReadOnlyStage || Boolean(submitting)) return;
    if (!targetOpen) {
      setDraftTarget(normalizeTarget(data.wait_target));
      setLocalError('');
    }
    setTargetOpen((v) => !v);
  };

  const targetEditor = targetOpen && !isReadOnlyStage && (
    <div className="mt-2 space-y-2 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/55 p-2.5 text-xs">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[var(--text-primary)]">
        <label className="inline-flex cursor-pointer items-center gap-1.5">
          <input
            type="checkbox"
            checked={draftTarget.require_local}
            disabled={Boolean(submitting)}
            onChange={(e) => setDraftTarget((d) => ({ ...d, require_local: e.target.checked }))}
            className="accent-[var(--accent)]"
          />
          须有本地副本
        </label>
        <label className="inline-flex cursor-pointer items-center gap-1.5">
          <input
            type="checkbox"
            checked={draftTarget.subtitled}
            disabled={Boolean(submitting)}
            onChange={(e) => setDraftTarget((d) => ({ ...d, subtitled: e.target.checked }))}
            className="accent-[var(--accent)]"
          />
          有中文字幕
        </label>
      </div>
      <div className="flex flex-wrap items-center gap-1" role="group" aria-label="最低画质">
        {MIN_RES_OPTIONS.map(([val, label]) => (
          <button
            key={val}
            type="button"
            disabled={Boolean(submitting)}
            aria-pressed={draftTarget.min_resolution === val}
            onClick={() => setDraftTarget((d) => ({ ...d, min_resolution: val }))}
            className={`cursor-pointer rounded-full px-2 py-0.5 text-[11px] ${
              draftTarget.min_resolution === val
                ? 'bg-[var(--soft)] font-medium text-[var(--ink)]'
                : 'bg-[var(--stroke)] text-[var(--text-dim)] hover:text-[var(--text-primary)]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-dim)]">
        <span>{draftTargetText ? `等待条件：${draftTargetText}` : '至少选一项条件；仅记录目标，不会启动下载'}</span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <PrimaryCta
          size="sm"
          disabled={Boolean(submitting) || !hasAnyTarget(draftTarget)}
          onClick={() => void submitChoice('want', draftTarget)}
        >
          {submitting === 'want' ? '保存中…' : hasSavedTarget || isWanted ? '保存等待条件' : '加入想看并等此版'}
        </PrimaryCta>
        {hasSavedTarget && (
          <GlassCapsule
            size="sm"
            disabled={Boolean(submitting)}
            onClick={() => void submitChoice('want')}
          >
            改回普通想看
          </GlassCapsule>
        )}
        <GlassCapsule size="sm" disabled={Boolean(submitting)} onClick={() => setTargetOpen(false)}>
          取消
        </GlassCapsule>
      </div>
    </div>
  );

  // 克制态：普通已有片源且无订阅/等待上下文，仅按需展开「等其他版本」。
  if (placement === 'files' && !data.owned) return null;
  if (data.owned && placement && placement !== 'files') {
    if (placement === 'hidden-owned') return null;
    const active = jobs.find(j => ['进行中', '排队中', '已暂停'].includes(formatJobState(j.state).label));
    const hint = hasReviewJob ? '下载需处理' : active ? '下载' + formatJobState(active.state).label
      : targetArrivedOffline ? '目标版本离线' : hasSavedTarget && !data.target_met ? '等待其他版本' : '';
    if (!hint) return null;
    return <button type="button" className="text-xs text-[var(--ink)]" onClick={onManage}>{hint} ›</button>;
  }
  // 文件页里对已有片源的收录状态，始终收成安静的一行状态条（仅在存在进行中/异常任务时附加一行任务提醒），不抢版本列表的主角位。
  const attentionJobs = jobs.filter((j) => {
    const st = formatJobState(j.state);
    return st.needsReview || ['进行中', '排队中', '已暂停', '失败'].includes(st.label);
  });

  if (placement === 'files' && data.owned) {
    const completedProviders = dedupeTexts(
      jobs
        .filter((j) => formatJobState(j.state).label === '已完成')
        .map((j) => (sanitizeText(j.provider) === 'thunder' ? '迅雷' : sanitizeText(j.provider))),
    );
    const quietBadge = isTombstoned
      ? '已跳过'
      : targetArrivedOffline
        ? '目标版暂离线'
        : isWanted
          ? '想看'
          : isDeferred
            ? '稍后决定'
            : data.target_met
              ? '目标已满足'
              : statusLabel || '已收录';
    const summaryBits = [
      completedProviders.length > 0
        ? `经由${completedProviders.join(' / ')}下载收录`
        : origins.length > 0
          ? `来自${origins[0]}`
          : '',
      savedTargetText
        ? data.target_met
          ? `已满足 ${savedTargetText}`
          : `等待 ${savedTargetText}`
        : '',
      isReadOnlyStage ? (progressLabel || READ_ONLY_STAGE_TEXT[stage] || '当前状态只读') : '',
      !isReadOnlyStage && isWanted && resourceCount > 0 ? `已有 ${resourceCount} 条资源线索` : '',
    ].filter(Boolean);

    return (
      <section aria-label="收录状态" className="min-w-0 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.07] bg-white/[0.025] px-3 py-2 text-xs">
          <div className="flex flex-wrap items-center gap-2 min-w-0 text-[11px] text-[var(--text-dim)]">
            <span
              className={`inline-flex items-center gap-1 font-medium shrink-0 ${
                targetArrivedOffline
                  ? 'text-[var(--gold)]'
                  : isTombstoned
                    ? 'text-[var(--text-faint)]'
                    : 'text-[var(--ink)]'
              }`}
            >
              <CheckCircle2 className="w-3.5 h-3.5" />
              {quietBadge}
            </span>
            {summaryBits.length > 0 ? <span className="truncate">{summaryBits.join(' · ')}</span> : null}
          </div>
          <div className="flex flex-wrap items-center gap-3 shrink-0 text-[11px]">
            {canJumpMatchedVersion ? (
              <button
                type="button"
                onClick={() => onOpenVersion?.(matchedSourceId)}
                className="cursor-pointer font-medium text-[var(--ink)] hover:underline"
              >
                定位版本 ›
              </button>
            ) : null}
            {hasJobs ? (
              <button
                type="button"
                onClick={() => navigate(hasReviewJob ? '/downloads?tab=review' : '/downloads')}
                className="cursor-pointer text-[var(--text-dim)] hover:text-white transition-colors"
              >
                下载记录 ›
              </button>
            ) : null}
            {!isReadOnlyStage && isWanted ? (
              <button
                type="button"
                disabled={Boolean(submitting)}
                onClick={() => void submitChoice('cancel')}
                className="cursor-pointer text-[var(--text-dim)] hover:text-white transition-colors disabled:opacity-50"
              >
                {submitting === 'cancel' ? '处理中…' : '取消想看'}
              </button>
            ) : null}
            {!isReadOnlyStage ? (
              <button
                type="button"
                aria-expanded={targetOpen}
                disabled={Boolean(submitting)}
                onClick={toggleTargetPanel}
                className="inline-flex cursor-pointer items-center gap-1 text-[var(--text-dim)] hover:text-[var(--ink)] transition-colors"
              >
                <span>{hasSavedTarget ? '修改等待条件' : '等其他版本'}</span>
                <ChevronDown className={`size-3 transition-transform ${targetOpen ? 'rotate-180' : ''}`} />
              </button>
            ) : null}
          </div>
        </div>
        {attentionJobs.length > 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--gold)]/30 bg-[var(--gold)]/[0.07] px-3 py-1.5 text-[11px]">
            <div className="flex flex-wrap items-center gap-2 min-w-0 text-[var(--text-dim)]">
              {attentionJobs.slice(0, 2).map((job, idx) => {
                const st = formatJobState(job.state);
                const provider = sanitizeText(job.provider) === 'thunder' ? '迅雷' : sanitizeText(job.provider);
                const prog = st.label === '进行中' ? formatJobProgress(job.progress) : '';
                return (
                  <span key={`${String(job.task_id ?? idx)}-${idx}`} className="inline-flex items-center gap-1.5">
                    <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${st.tone}`}>{st.label}</span>
                    {provider ? <span className="text-[var(--text-primary)]">{provider}</span> : null}
                    {prog ? <span className="tabular-nums text-[var(--text-faint)]">{prog}</span> : null}
                  </span>
                );
              })}
            </div>
            <button
              type="button"
              onClick={() => navigate(hasReviewJob ? '/downloads?tab=review' : '/downloads')}
              className="cursor-pointer font-medium text-[var(--gold)] hover:underline shrink-0"
            >
              前往下载中心 ›
            </button>
          </div>
        ) : null}
        {localError ? <p className="text-xs text-[var(--danger)]">{localError}</p> : null}
        {targetEditor}
      </section>
    );
  }

  if (isMinimalOwned) {
    return (
      <section aria-label="版本等待" className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            aria-expanded={targetOpen}
            onClick={toggleTargetPanel}
            className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-[var(--stroke)] bg-[var(--card)]/70 px-2.5 py-1 text-xs text-[var(--text-dim)] hover:border-[var(--ink)] hover:text-[var(--text-primary)] transition-colors"
          >
            <span>等其他版本</span>
            <ChevronDown className={`size-3 transition-transform ${targetOpen ? 'rotate-180' : ''}`} />
          </button>
          {localError && <span className="text-xs text-[var(--danger)]">{localError}</span>}
        </div>
        {targetEditor}
      </section>
    );
  }

  const stateBadgeText = isTombstoned
    ? '已跳过'
    : isWanted
      ? '想看'
      : isDeferred
        ? '稍后决定'
        : data.target_met
          ? '目标已满足'
          : statusLabel || (!data.owned ? '已收录 · 暂无片源' : '');

  const wantedGapHint =
    isWanted && (!data.owned || (hasSavedTarget && !data.target_met))
      ? releaseInfo.upcoming
        ? `尚未发行（${releaseInfo.text}）`
        : resourceCount > 0
          ? `已有 ${resourceCount} 条资源线索`
          : !hasJobs
            ? '暂无线索'
            : ''
      : '';

  return (
    <section
      aria-label="收录与想看状态"
      className="min-w-0 rounded-2xl border border-[var(--stroke)] bg-[var(--card)]/75 px-3 py-2.5 text-xs space-y-2"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        {stateBadgeText && (
          <span
            className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
              isWanted || data.target_met
                ? 'bg-[var(--soft)] text-[var(--ink)]'
                : isTombstoned
                  ? 'bg-[var(--stroke)] text-[var(--text-faint)]'
                  : 'bg-[var(--stroke)] text-[var(--text-primary)]'
            }`}
          >
            {stateBadgeText}
          </span>
        )}
        {statusLabel && statusLabel !== stateBadgeText && (
          <span className="rounded-full bg-[var(--stroke)] px-2 py-0.5 text-[11px] text-[var(--text-dim)]">
            {statusLabel}
          </span>
        )}
        {savedTargetText && (
          <span className="rounded-full border border-[var(--stroke-hi)] bg-[var(--bg-root)]/45 px-2 py-0.5 text-[11px] text-[var(--text-dim)]">
            {data.target_met ? `目标 ${savedTargetText}` : `等待 ${savedTargetText}`}
          </span>
        )}
        {targetArrivedOffline && (
          <span className="rounded-full bg-[var(--gold)]/15 px-2 py-0.5 text-[11px] font-medium text-[var(--gold)]">
            目标版暂离线
          </span>
        )}
        {marks.map((m) => (
          <span key={m} className="rounded-full bg-[var(--stroke)] px-1.5 py-0.5 text-[10px] text-[var(--text-dim)]">
            {m}
          </span>
        ))}
        {canJumpMatchedVersion && (
          <button
            type="button"
            onClick={() => onOpenVersion?.(matchedSourceId)}
            className="ml-auto shrink-0 cursor-pointer text-[11px] font-medium text-[var(--ink)] hover:underline"
          >
            查看已满足版本 ›
          </button>
        )}
      </div>

      {(origins.length > 0 || reasons.length > 0 || notes.length > 0) && (
        <div className="space-y-0.5 text-[11px] leading-relaxed text-[var(--text-dim)]">
          {origins.length > 0 && (
            <p className="break-words">
              <span className="text-[var(--text-faint)]">来源：</span>
              {origins.join(' · ')}
            </p>
          )}
          {reasons.length > 0 && (
            <p className="break-words">
              <span className="text-[var(--text-faint)]">收录依据：</span>
              {reasons.join(' · ')}
            </p>
          )}
          {notes.length > 0 && (
            <p className="break-words">
              <span className="text-[var(--text-faint)]">补充线索：</span>
              {notes.join(' · ')}
            </p>
          )}
        </div>
      )}

      {(progressLabel || wantedGapHint || isReadOnlyStage || resourceCount > 0) && (
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-[var(--text-dim)]">
          {isReadOnlyStage && (
            <span className="text-[var(--gold)]">
              {progressLabel || READ_ONLY_STAGE_TEXT[stage] || '当前状态为只读，请先核对后再操作。'}
            </span>
          )}
          {!isReadOnlyStage && progressLabel && <span>{progressLabel}</span>}
          {!isReadOnlyStage && wantedGapHint && <span>{wantedGapHint}</span>}
          {resourceCount > 0 && (
            <button
              type="button"
              onClick={openPicksResource}
              className="inline-flex cursor-pointer items-center gap-0.5 font-medium text-[var(--ink)] hover:underline"
            >
              <span>查看资源（{resourceCount}）</span>
              <ExternalLink className="size-3" />
            </button>
          )}
        </div>
      )}

      {hasJobs && (
        <div className="space-y-1 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/45 p-2 text-[11px]">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[var(--text-faint)]">相关任务（{jobs.length}）</span>
            <button
              type="button"
              onClick={() => navigate(hasReviewJob ? '/downloads?tab=review' : '/downloads')}
              className="cursor-pointer text-[var(--ink)] hover:underline"
            >
              下载中心 ›
            </button>
          </div>
          <ul className="space-y-1">
            {jobs.map((job, idx) => {
              const st = formatJobState(job.state);
              const provider = sanitizeText(job.provider) === 'thunder' ? '迅雷' : sanitizeText(job.provider);
              const mark = sanitizeText(job.target_mark);
              const prog = st.label === '进行中' ? formatJobProgress(job.progress) : '';
              return (
                <li
                  key={`${String(job.task_id ?? idx)}-${idx}`}
                  className="flex flex-wrap items-center gap-1.5 text-[var(--text-dim)]"
                >
                  <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${st.tone}`}>{st.label}</span>
                  {provider && <span className="text-[var(--text-primary)]">{provider}</span>}
                  {mark && <span>· {mark}</span>}
                  {prog && <span className="tabular-nums text-[var(--text-faint)]">{prog}</span>}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {!isReadOnlyStage && (
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          {isTombstoned ? (
            <>
              <GlassCapsule size="sm" onClick={() => navigate('/library/picks?mode=tombstones')}>
                前往跳过历史恢复
              </GlassCapsule>
              {canRevert && (
                <GlassCapsule size="sm" disabled={Boolean(submitting)} onClick={() => void submitChoice('revert')}>
                  {submitting === 'revert' ? '撤销中…' : '撤销跳过'}
                </GlassCapsule>
              )}
            </>
          ) : isWanted ? (
            <>
              <GlassCapsule
                size="sm"
                active
                disabled={Boolean(submitting)}
                title="取消想看，保留已有档案且不影响下载"
                onClick={() => void submitChoice('cancel')}
              >
                {submitting === 'cancel' ? '处理中…' : '取消想看'}
              </GlassCapsule>
              <GlassCapsule size="sm" aria-expanded={targetOpen} disabled={Boolean(submitting)} onClick={toggleTargetPanel}>
                {hasSavedTarget ? '修改等待条件' : '等特定版本'}
              </GlassCapsule>
              {canRevert && (
                <GlassCapsule size="sm" dim disabled={Boolean(submitting)} onClick={() => void submitChoice('revert')}>
                  {submitting === 'revert' ? '撤销中…' : '撤销'}
                </GlassCapsule>
              )}
            </>
          ) : data.owned && (data.target_met || isFulfilled) ? (
            <>
              <GlassCapsule size="sm" dim aria-expanded={targetOpen} disabled={Boolean(submitting)} onClick={toggleTargetPanel}>
                {hasSavedTarget ? '修改等待条件' : '等其他版本'}
              </GlassCapsule>
              {canRevert && (
                <GlassCapsule size="sm" dim disabled={Boolean(submitting)} onClick={() => void submitChoice('revert')}>
                  {submitting === 'revert' ? '撤销中…' : '撤销'}
                </GlassCapsule>
              )}
            </>
          ) : (
            <>
              <PrimaryCta
                size="sm"
                disabled={Boolean(submitting)}
                title="表达希望获得此片，不会启动下载"
                onClick={() => void submitChoice('want')}
              >
                {submitting === 'want' ? '提交中…' : '♡ 想看'}
              </PrimaryCta>
              {!isDeferred && data.id !== null && (
                <GlassCapsule size="sm" disabled={Boolean(submitting)} onClick={() => void submitChoice('defer')}>
                  {submitting === 'defer' ? '处理中…' : '稍后决定'}
                </GlassCapsule>
              )}
              {data.id !== null && (
                <GlassCapsule size="sm" disabled={Boolean(submitting)} onClick={() => void submitChoice('tombstone')}>
                  {submitting === 'tombstone' ? '处理中…' : '跳过'}
                </GlassCapsule>
              )}
              <GlassCapsule size="sm" dim aria-expanded={targetOpen} disabled={Boolean(submitting)} onClick={toggleTargetPanel}>
                {hasSavedTarget ? '修改等待条件' : data.owned ? '等其他版本' : '等特定版本'}
              </GlassCapsule>
              {canRevert && (
                <GlassCapsule size="sm" dim disabled={Boolean(submitting)} onClick={() => void submitChoice('revert')}>
                  {submitting === 'revert' ? '撤销中…' : '撤销'}
                </GlassCapsule>
              )}
            </>
          )}
          {!data.owned && !isWanted && !isTombstoned && (
            <span className="text-[11px] text-[var(--text-faint)]">仅表达希望获得此片，不会启动下载</span>
          )}
        </div>
      )}

      {isReadOnlyStage && (isTombstoned || stage === 'ignored') && (
        <div>
          <GlassCapsule size="sm" onClick={() => navigate('/library/picks?mode=tombstones')}>
            前往跳过历史
          </GlassCapsule>
        </div>
      )}

      {localError && (
        <div role="alert" className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--danger)]">
          <span>{localError}</span>
          <button
            type="button"
            onClick={() => { setLocalError(''); void refetch(); }}
            className="inline-flex cursor-pointer items-center gap-1 text-[var(--ink)] hover:underline"
          >
            <RefreshCw className="size-3" /> 刷新
          </button>
        </div>
      )}

      {targetEditor}
    </section>
  );
};
