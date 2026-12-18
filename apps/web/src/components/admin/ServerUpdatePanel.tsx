import React, { useCallback, useEffect, useRef, useState } from 'react';
import { transport } from '@/adapters/transport';
import { GlassCapsule, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';

const SERVER_UPDATE_PATH = '/api/v1/update/server';
const SERVER_ENROLLMENT_PATH = '/api/v1/update/enrollment';
const GET_TIMEOUT_MS = 10000;
const POST_TIMEOUT_MS = 15000;
const POLL_INTERVAL_MS = 5000;
const VERIFY_INITIAL_DELAY_MS = 1500;

type AvailableKind = 'new' | 'retry' | 'replacement' | 'invalid';

interface UpdateTargetInfo {
  target: string;
  version: string;
  notes: string;
  kind?: string;
}

interface ServerUpdateJob {
  id: string;
  target: string;
  version: string;
  state: string;
  revision: number;
  scheduled: boolean;
  start_at: string;
  stop_at: string;
  message: string;
  busy: Record<string, number>;
  can_cancel: boolean;
  can_reschedule: boolean;
  backup_verified: boolean;
}

type ServerEnrollmentState = 'ready' | 'prepared' | 'unsupported' | 'busy';

interface ServerEnrollmentInfo {
  state: ServerEnrollmentState;
  message: string;
  expires?: number;
  remaining_seconds?: number;
}

type ServerEnrollmentAction = 'prepare' | 'cancel';

interface ServerUpdateSnapshot {
  paired: boolean;
  instance: string;
  server_name: string;
  current: string;
  reason: string;
  message: string;
  zone: string;
  night: string;
  available: UpdateTargetInfo | null;
  rollback: UpdateTargetInfo | null;
  job: ServerUpdateJob | null;
  enrollment?: ServerEnrollmentInfo | null;
}

type ServerUpdateAction =
  | 'upgrade'
  | 'schedule'
  | 'now'
  | 'tonight'
  | 'cancel'
  | 'rollback';

interface ServerUpdateActionPayload {
  action: ServerUpdateAction;
  instance: string;
  target: string;
  job_id: string;
  revision: number;
}

type ViewMode = 'loading' | 'ready' | 'unsupported' | 'hidden';

interface PanelNotice {
  kind: 'verifying' | 'reconnecting' | 'offline';
  text: string;
}

const TERMINAL_JOB_STATES = new Set([
  'complete',
  'cancelled',
  'restored',
  'failed',
]);

const FAILED_RETRY_STATES = new Set(['restored', 'failed']);
const COMPLETE_DIGEST_RE = /^[a-f0-9]{64}$/;

const WAITING_JOB_STATES = new Set(['scheduled', 'waiting']);
const RESTORING_JOB_STATES = new Set(['restoring']);
const ENROLLMENT_STATES = new Set<ServerEnrollmentState>([
  'ready',
  'prepared',
  'unsupported',
  'busy',
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function isServerUpdateSnapshot(value: unknown): value is ServerUpdateSnapshot {
  if (!isRecord(value)) return false;
  return typeof value.paired === 'boolean';
}

function extractHttpStatus(err: unknown): number | null {
  if (!isRecord(err)) return null;
  if (typeof err.status === 'number') return err.status;
  if (typeof err.statusCode === 'number') return err.statusCode;
  if (typeof err.httpStatus === 'number') return err.httpStatus;
  if (isRecord(err.response) && typeof err.response.status === 'number') {
    return err.response.status;
  }
  return null;
}

function getNormalizedJobState(job: ServerUpdateJob | null): string {
  if (!job || typeof job.state !== 'string') return '';
  return job.state.trim().toLowerCase();
}

function getJobStatusLabel(job: ServerUpdateJob): string {
  const state = getNormalizedJobState(job);
  if (state === 'complete') return '已完成';
  if (state === 'cancelled') return '已取消';
  if (state === 'restored') return '已恢复';
  if (state === 'failed') return '未完成';
  if (state === 'rescue') return '需人工处理';
  if (WAITING_JOB_STATES.has(state)) {
    return job.scheduled ? '已预约' : '等待空闲';
  }
  if (RESTORING_JOB_STATES.has(state)) return '恢复中';
  return '进行中';
}

function isCompleteDigestTarget(value: unknown): value is string {
  return typeof value === 'string' && value.length === 64 && COMPLETE_DIGEST_RE.test(value);
}

function isSameFailedTarget(
  job: ServerUpdateJob | null,
  available: UpdateTargetInfo | null,
): boolean {
  if (!job || !available) return false;
  const state = getNormalizedJobState(job);
  if (!FAILED_RETRY_STATES.has(state)) return false;
  if (
    !isCompleteDigestTarget(job.target) ||
    !isCompleteDigestTarget(available.target)
  ) {
    return false;
  }
  return job.target === available.target;
}

function resolveAvailableKind(
  job: ServerUpdateJob | null,
  available: UpdateTargetInfo | null,
): AvailableKind | null {
  if (!available) return null;
  if (!isCompleteDigestTarget(available.target)) return 'invalid';

  const rawKind = available.kind;
  const hasKind = Object.prototype.hasOwnProperty.call(available, 'kind');
  const isFailedOrRestored =
    job !== null && FAILED_RETRY_STATES.has(getNormalizedJobState(job));

  if (hasKind) {
    if (rawKind === 'new') return 'new';
    if (isFailedOrRestored && (rawKind === 'replacement' || rawKind === 'retry')) return rawKind;
    return 'invalid';
  }

  if (isSameFailedTarget(job, available)) return 'retry';
  if (
    isFailedOrRestored &&
    isCompleteDigestTarget(job?.target) &&
    job?.version?.trim() &&
    job.version.trim() === available.version?.trim()
  ) {
    return 'replacement';
  }
  return 'new';
}

function getValidEnrollment(
  snapshot: ServerUpdateSnapshot | null,
): ServerEnrollmentInfo | null {
  if (!snapshot || snapshot.paired) return null;
  const raw = snapshot.enrollment;
  if (!isRecord(raw) || typeof raw.state !== 'string') return null;
  const state = raw.state.trim().toLowerCase() as ServerEnrollmentState;
  if (!ENROLLMENT_STATES.has(state)) return null;
  const message = typeof raw.message === 'string' ? raw.message : '';
  const expires =
    typeof raw.expires === 'number' &&
    Number.isFinite(raw.expires) &&
    raw.expires > 0
      ? raw.expires
      : undefined;
  return { state, message, expires };
}

function formatEnrollmentExpiry(
  expiresSec: number | undefined,
  zone?: string,
): string {
  if (
    typeof expiresSec !== 'number' ||
    !Number.isFinite(expiresSec) ||
    expiresSec <= 0
  ) {
    return '';
  }
  const date = new Date(expiresSec * 1000);
  if (Number.isNaN(date.getTime())) return '';

  const trimmedZone = typeof zone === 'string' ? zone.trim() : '';
  if (trimmedZone) {
    try {
      const formatted = new Intl.DateTimeFormat('zh-CN', {
        timeZone: trimmedZone,
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).format(date);
      return `${formatted}（${trimmedZone}）`;
    } catch {
      // Fallback to browser local timezone when zone is not an IANA identifier.
    }
  }

  try {
    return new Intl.DateTimeFormat('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(date) + '（本机时间）';
  } catch {
    const mm = String(date.getMonth() + 1).padStart(2, '0');
    const dd = String(date.getDate()).padStart(2, '0');
    const hh = String(date.getHours()).padStart(2, '0');
    const min = String(date.getMinutes()).padStart(2, '0');
    return `${mm}/${dd} ${hh}:${min}（本机时间）`;
  }
}

export const ServerUpdatePanel: React.FC = () => {
  const [viewMode, setViewMode] = useState<ViewMode>('loading');
  const [snapshot, setSnapshot] = useState<ServerUpdateSnapshot | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [submittingAction, setSubmittingAction] = useState<ServerUpdateAction | null>(null);
  const [submittingEnrollment, setSubmittingEnrollment] = useState<ServerEnrollmentAction | null>(null);
  const [confirmRollback, setConfirmRollback] = useState(false);
  const [notice, setNotice] = useState<PanelNotice | null>(null);
  const [pollCycle, setPollCycle] = useState(0);

  const mountedRef = useRef(true);
  const requestGenRef = useRef(0);
  const getAbortRef = useRef<AbortController | null>(null);
  const postAbortRef = useRef<AbortController | null>(null);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const submittingRef = useRef(false);
  const snapshotRef = useRef<ServerUpdateSnapshot | null>(null);
  const lastInstanceRef = useRef<string>('');
  const lastRollbackTargetRef = useRef<string | null>(null);
  const verifyFastCheckRef = useRef(false);

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const applySnapshot = useCallback((next: ServerUpdateSnapshot) => {
    const prevInstance = lastInstanceRef.current;
    const nextInstance = typeof next.instance === 'string' ? next.instance : '';
    const nextRollbackTarget = next.rollback?.target ?? null;

    if (
      (prevInstance && nextInstance && prevInstance !== nextInstance) ||
      nextRollbackTarget !== lastRollbackTargetRef.current ||
      !next.paired
    ) {
      setConfirmRollback(false);
    }

    lastInstanceRef.current = nextInstance;
    lastRollbackTargetRef.current = nextRollbackTarget;
    snapshotRef.current = next;
    verifyFastCheckRef.current = false;
    setSnapshot(next);
    setViewMode('ready');
    setNotice(null);
  }, []);

  const fetchSnapshot = useCallback(
    async (options?: { manual?: boolean }) => {
      if (!mountedRef.current || submittingRef.current) return;

      clearPollTimer();
      getAbortRef.current?.abort();

      const controller = new AbortController();
      getAbortRef.current = controller;
      const myGen = ++requestGenRef.current;

      if (options?.manual) {
        setRefreshing(true);
      }

      try {
        const data = await transport.request<ServerUpdateSnapshot>(
          SERVER_UPDATE_PATH,
          {
            method: 'GET',
            signal: controller.signal,
            timeoutMs: GET_TIMEOUT_MS,
          },
        );

        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          myGen !== requestGenRef.current
        ) {
          return;
        }

        if (!isServerUpdateSnapshot(data)) {
          if (!snapshotRef.current) {
            setViewMode('unsupported');
            setNotice(null);
          } else {
            setViewMode('ready');
            setNotice((prev) =>
              prev?.kind === 'verifying'
                ? prev
                : {
                    kind: 'reconnecting',
                    text: '与服务器暂时断开，正在重新连接并核对进度。',
                  },
            );
            setPollCycle((c) => c + 1);
          }
          return;
        }

        applySnapshot(data);
        setPollCycle((c) => c + 1);
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          myGen !== requestGenRef.current
        ) {
          return;
        }

        const status = extractHttpStatus(err);
        if (status === 401 || status === 403) {
          snapshotRef.current = null;
          setSnapshot(null);
          setNotice(null);
          setConfirmRollback(false);
          setViewMode('hidden');
          return;
        }

        if (status === 404 || status === 405 || status === 501) {
          snapshotRef.current = null;
          setSnapshot(null);
          setNotice(null);
          setConfirmRollback(false);
          setViewMode('unsupported');
          return;
        }

        setViewMode('ready');
        if (snapshotRef.current) {
          setNotice((prev) =>
            prev?.kind === 'verifying'
              ? prev
              : {
                  kind: 'reconnecting',
                  text: '与服务器暂时断开，正在重新连接并核对进度。',
                },
          );
        } else {
          setNotice({
            kind: 'offline',
            text: '暂时连不上升级服务，正在重试。',
          });
        }
        setPollCycle((c) => c + 1);
      } finally {
        if (getAbortRef.current === controller) {
          getAbortRef.current = null;
        }
        if (mountedRef.current && myGen === requestGenRef.current) {
          setRefreshing(false);
        }
      }
    },
    [applySnapshot, clearPollTimer],
  );

  useEffect(() => {
    mountedRef.current = true;
    void fetchSnapshot({ manual: false });

    return () => {
      mountedRef.current = false;
      requestGenRef.current += 1;
      clearPollTimer();
      getAbortRef.current?.abort();
      getAbortRef.current = null;
      postAbortRef.current?.abort();
      postAbortRef.current = null;
      submittingRef.current = false;
    };
  }, [clearPollTimer, fetchSnapshot]);

  const currentJob = snapshot?.job ?? null;
  const currentJobState = getNormalizedJobState(currentJob);
  const isTerminalJob = currentJob !== null && TERMINAL_JOB_STATES.has(currentJobState);
  const isRestoredOrFailedJob =
    currentJob !== null && FAILED_RETRY_STATES.has(currentJobState);
  const isRescueJob = currentJob !== null && currentJobState === 'rescue';
  const isActiveJob = currentJob !== null && !isTerminalJob && !isRescueJob;
  const canCreateJob = Boolean(snapshot?.paired) && !isActiveJob && !isRescueJob;
  const availableKind = resolveAvailableKind(
    currentJob,
    snapshot?.available ?? null,
  );
  const isRetryFailedTarget = availableKind === 'retry';
  const changedPackageSameVersion = availableKind === 'replacement';
  const shouldPollJob = Boolean(snapshot?.paired) && isActiveJob;

  const isSubmitting =
    submittingAction !== null || submittingEnrollment !== null;

  const shouldPoll =
    viewMode !== 'hidden' &&
    viewMode !== 'unsupported' &&
    viewMode !== 'loading' &&
    !isSubmitting &&
    (shouldPollJob || notice !== null);

  useEffect(() => {
    clearPollTimer();
    if (!shouldPoll) return;

    const delayMs = verifyFastCheckRef.current
      ? VERIFY_INITIAL_DELAY_MS
      : POLL_INTERVAL_MS;

    pollTimerRef.current = setTimeout(() => {
      verifyFastCheckRef.current = false;
      void fetchSnapshot({ manual: false });
    }, delayMs);

    return clearPollTimer;
  }, [clearPollTimer, fetchSnapshot, notice, pollCycle, shouldPoll]);

  // The remaining lifetime is server-relative. A client clock skew must not
  // prematurely expire the grant, and expiry is only ever rechecked via GET.
  useEffect(() => {
    const grant = snapshot?.enrollment;
    const remaining = grant?.remaining_seconds;
    if (shouldPoll || isSubmitting || viewMode !== 'ready' || snapshot?.paired ||
        grant?.state !== 'prepared' || typeof remaining !== 'number' ||
        !Number.isFinite(remaining) || remaining < 0 || remaining > 1800) return;
    const timer = setTimeout(() => {
      void fetchSnapshot({ manual: false });
    }, (remaining + 1) * 1000);
    return () => clearTimeout(timer);
  }, [fetchSnapshot, isSubmitting, shouldPoll, snapshot, viewMode]);

  const submitAction = useCallback(
    async (action: ServerUpdateAction) => {
      const current = snapshotRef.current;
      if (submittingRef.current || !current || !current.paired) return;

      const existingJob = current.job ?? null;
      const existingState = getNormalizedJobState(existingJob);
      const existingAllowsCreate =
        existingJob === null || TERMINAL_JOB_STATES.has(existingState);

      let target = '';
      let jobId = '';
      let revision = 0;

      if (action === 'upgrade' || action === 'schedule') {
        const targetKind = resolveAvailableKind(existingJob, current.available);
        if (
          !existingAllowsCreate ||
          !current.available ||
          !targetKind ||
          targetKind === 'invalid'
        ) {
          return;
        }
        target = current.available.target;
        jobId = existingJob ? existingJob.id : '';
        revision = existingJob ? existingJob.revision : 0;
      } else if (action === 'rollback') {
        if (!existingAllowsCreate || !current.rollback) return;
        target = current.rollback.target;
        jobId = existingJob ? existingJob.id : '';
        revision = existingJob ? existingJob.revision : 0;
      } else if (action === 'now' || action === 'tonight') {
        if (!existingJob || !existingJob.can_reschedule) return;
        target = existingJob.target;
        jobId = existingJob.id;
        revision = existingJob.revision;
      } else {
        if (!existingJob || !existingJob.can_cancel) return;
        target = existingJob.target;
        jobId = existingJob.id;
        revision = existingJob.revision;
      }

      const payload: ServerUpdateActionPayload = {
        action,
        instance: typeof current.instance === 'string' ? current.instance : '',
        target: typeof target === 'string' ? target : '',
        job_id: typeof jobId === 'string' ? jobId : '',
        revision:
          typeof revision === 'number' && Number.isFinite(revision)
            ? revision
            : 0,
      };

      submittingRef.current = true;
      setSubmittingAction(action);
      setConfirmRollback(false);
      clearPollTimer();
      getAbortRef.current?.abort();
      getAbortRef.current = null;
      postAbortRef.current?.abort();

      const controller = new AbortController();
      postAbortRef.current = controller;
      const myGen = ++requestGenRef.current;

      try {
        const data = await transport.request<ServerUpdateSnapshot>(
          SERVER_UPDATE_PATH,
          {
            method: 'POST',
            body: JSON.stringify(payload),
            signal: controller.signal,
            timeoutMs: POST_TIMEOUT_MS,
          },
        );

        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          myGen !== requestGenRef.current
        ) {
          return;
        }

        if (isServerUpdateSnapshot(data)) {
          applySnapshot(data);
        } else {
          verifyFastCheckRef.current = true;
          setNotice({
            kind: 'verifying',
            text: '正在核对是否已受理，不会重复提交。',
          });
        }
        setPollCycle((c) => c + 1);
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          myGen !== requestGenRef.current
        ) {
          return;
        }

        const status = extractHttpStatus(err);
        if (status === 401 || status === 403) {
          snapshotRef.current = null;
          setSnapshot(null);
          setNotice(null);
          setViewMode('hidden');
          return;
        }

        if (status === 404 || status === 405 || status === 501) {
          snapshotRef.current = null;
          setSnapshot(null);
          setNotice(null);
          setViewMode('unsupported');
          return;
        }

        verifyFastCheckRef.current = true;
        setNotice({
          kind: 'verifying',
          text: '正在核对是否已受理，不会重复提交。',
        });
        setPollCycle((c) => c + 1);
      } finally {
        if (postAbortRef.current === controller) {
          postAbortRef.current = null;
        }
        submittingRef.current = false;
        if (mountedRef.current && myGen === requestGenRef.current) {
          setSubmittingAction(null);
        }
      }
    },
    [applySnapshot, clearPollTimer],
  );

  const submitEnrollmentAction = useCallback(
    async (action: ServerEnrollmentAction) => {
      const current = snapshotRef.current;
      if (submittingRef.current || !current || current.paired) return;

      const currentEnrollment = getValidEnrollment(current);
      if (!currentEnrollment) return;
      if (action === 'prepare' && currentEnrollment.state !== 'ready') return;
      if (action === 'cancel' && currentEnrollment.state !== 'prepared') return;

      submittingRef.current = true;
      setSubmittingEnrollment(action);
      setRefreshing(false);
      clearPollTimer();
      getAbortRef.current?.abort();
      getAbortRef.current = null;
      postAbortRef.current?.abort();

      const controller = new AbortController();
      postAbortRef.current = controller;
      const myGen = ++requestGenRef.current;

      try {
        const data = await transport.request<ServerUpdateSnapshot>(
          SERVER_ENROLLMENT_PATH,
          {
            method: 'POST',
            body: JSON.stringify({ action }),
            signal: controller.signal,
            timeoutMs: POST_TIMEOUT_MS,
          },
        );

        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          myGen !== requestGenRef.current
        ) {
          return;
        }

        if (isServerUpdateSnapshot(data)) {
          applySnapshot(data);
        } else {
          verifyFastCheckRef.current = true;
          setNotice({
            kind: 'verifying',
            text: '正在核对接入准备状态，不会重复提交。',
          });
        }
        setPollCycle((c) => c + 1);
      } catch (err: unknown) {
        if (
          controller.signal.aborted ||
          !mountedRef.current ||
          myGen !== requestGenRef.current
        ) {
          return;
        }

        const status = extractHttpStatus(err);
        if (status === 401 || status === 403) {
          snapshotRef.current = null;
          setSnapshot(null);
          setNotice(null);
          setConfirmRollback(false);
          setViewMode('hidden');
          return;
        }

        verifyFastCheckRef.current = true;
        setNotice({
          kind: 'verifying',
          text: '正在核对接入准备状态，不会重复提交。',
        });
        setPollCycle((c) => c + 1);
      } finally {
        if (postAbortRef.current === controller) {
          postAbortRef.current = null;
        }
        submittingRef.current = false;
        if (mountedRef.current && myGen === requestGenRef.current) {
          setSubmittingEnrollment(null);
        }
      }
    },
    [applySnapshot, clearPollTimer],
  );

  if (viewMode === 'hidden') {
    return null;
  }

  const serverName = snapshot?.server_name?.trim() ?? '';
  const scopeText = serverName
    ? `管理「${serverName}」，不会更新客户端。`
    : '管理当前服务器，不会更新客户端。';

  if (viewMode === 'loading') {
    return (
      <section
        aria-label="版本与更新"
        className="glass-card p-4 sm:p-5 w-full min-w-0 max-w-full overflow-hidden flex flex-col gap-3"
      >
        <div className="min-w-0">
          <h3 className="text-base font-bold tracking-tight text-[var(--text-primary)] break-words">
            版本与更新
          </h3>
          <p className="text-xs text-[var(--text-dim)] mt-0.5 leading-relaxed break-words">
            {scopeText}
          </p>
        </div>
        <div className="flex flex-col gap-2">
          <SkeletonBlock className="h-4 w-40 max-w-full" />
          <SkeletonBlock className="h-10 w-full" />
        </div>
      </section>
    );
  }

  if (viewMode === 'unsupported') {
    return (
      <section
        aria-label="版本与更新"
        className="glass-card p-4 sm:p-5 w-full min-w-0 max-w-full overflow-hidden flex flex-col gap-2.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
          <h3 className="text-base font-bold tracking-tight text-[var(--text-primary)] break-words">
            版本与更新
          </h3>
          <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke)]">
            只读入口
          </span>
        </div>
        <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
          {scopeText}
        </p>
        <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
          当前连接的服务器暂不支持在线版本更新，已保留下方原有版本信息与备份入口。
        </p>
      </section>
    );
  }

  const actionLocked = isSubmitting || notice !== null;
  const zoneText = snapshot?.zone?.trim() ?? '';
  const nightText = snapshot?.night?.trim() ?? '';
  const currentVersion = snapshot?.current?.trim() ?? '';
  const topMessage = snapshot?.message?.trim() ?? '';
  const jobMessage = currentJob?.message?.trim() ?? '';
  const enrollment = getValidEnrollment(snapshot);
  const enrollmentMessage = enrollment?.message.trim() ?? '';
  const enrollmentExpiryText = formatEnrollmentExpiry(
    enrollment?.expires,
    zoneText,
  );
  const showTopMessage =
    Boolean(snapshot?.paired) && !isActiveJob && !isRescueJob &&
    Boolean(topMessage) &&
    topMessage !== jobMessage;

  return (
    <section
      aria-label="版本与更新"
      className="glass-card p-4 sm:p-5 w-full min-w-0 max-w-full overflow-hidden flex flex-col gap-3.5"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 min-w-0">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <h3 className="text-base font-bold tracking-tight text-[var(--text-primary)] break-words">
              版本与更新
            </h3>
            {snapshot && !snapshot.paired ? (
              <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke)] break-words">
                {enrollment?.state === 'prepared' ? '已准备接入' : '尚未接入'}
              </span>
            ) : null}
          </div>
          <p className="text-xs text-[var(--text-dim)] mt-0.5 leading-relaxed break-words">
            {scopeText}
          </p>
        </div>

        <GlassCapsule
          size="sm"
          dim
          disabled={refreshing || isSubmitting}
          onClick={() => {
            void fetchSnapshot({ manual: true });
          }}
          className="shrink-0 disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {refreshing ? '核对中…' : '刷新状态'}
        </GlassCapsule>
      </div>

      {notice ? (
        <div
          role="status"
          className="rounded-xl p-3 bg-[var(--soft)] border border-[var(--stroke)] text-xs text-[var(--text-primary)] leading-relaxed break-words"
        >
          {notice.text}
        </div>
      ) : null}

      {snapshot ? (
        <>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-[var(--text-dim)] min-w-0">
            <span className="min-w-0 break-words">
              当前版本{' '}
              <strong className="font-semibold text-[var(--text-primary)]">
                {currentVersion || '未提供'}
              </strong>
            </span>
            {zoneText ? (
              <span className="min-w-0 break-words">
                时区{' '}
                <span className="text-[var(--text-primary)]">{zoneText}</span>
              </span>
            ) : null}
            {snapshot.paired && nightText ? (
              <span className="min-w-0 break-words">
                夜间{' '}
                <span className="text-[var(--text-primary)]">{nightText}</span>
              </span>
            ) : null}
          </div>

          {!snapshot.paired ? (
            enrollment ? (
              enrollment.state === 'ready' ? (
                <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.18)] flex flex-col gap-2 min-w-0">
                  <div className="text-xs font-semibold text-[var(--text-primary)] break-words">
                    接入这台服务器
                  </div>
                  {enrollmentMessage || topMessage ? (
                    <p className="text-xs text-[var(--text-primary)] leading-relaxed break-words whitespace-pre-line">
                      {enrollmentMessage || topMessage}
                    </p>
                  ) : null}
                  <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                    先准备一份有效期 30 分钟的许可。这一步不会重启或升级。随后在运行服务器的设备上，用同版本安装器接入一次。
                  </p>
                  <div className="flex flex-wrap items-center gap-2 pt-0.5">
                    <PrimaryCta
                      size="sm"
                      disabled={actionLocked}
                      onClick={() => {
                        void submitEnrollmentAction('prepare');
                      }}
                      className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      {submittingEnrollment === 'prepare'
                        ? '正在准备…'
                        : '准备接入'}
                    </PrimaryCta>
                  </div>
                </div>
              ) : enrollment.state === 'prepared' ? (
                <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.22)] flex flex-col gap-2 min-w-0">
                  <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                    <span className="text-xs font-semibold text-[var(--text-primary)] break-words">
                      等待本机安装器
                    </span>
                    {enrollmentExpiryText ? (
                      <span className="text-[11px] text-[var(--text-dim)] break-words">
                        截止时间{' '}
                        <strong className="font-semibold text-[var(--text-primary)]">
                          {enrollmentExpiryText}
                        </strong>
                      </span>
                    ) : null}
                  </div>
                  {enrollmentMessage ? (
                    <p className="text-xs text-[var(--text-primary)] leading-relaxed break-words whitespace-pre-line">
                      {enrollmentMessage}
                    </p>
                  ) : null}
                  <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                    等播放和任务结束后，正常退出原服务。用服务器上与当前版本
                    {currentVersion ? `（${currentVersion}）` : ''}
                    相同的安装器接入已有安装。安装器会检查签名、自动备份并试运行。
                  </p>
                  <p className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">
                    接入后用安装器启动服务。许可过期可重新准备。没有配套安装器时请保留原启动和备份方式。
                  </p>
                  <div className="flex flex-wrap items-center gap-2 pt-0.5">
                    <GlassCapsule
                      size="sm"
                      dim
                      disabled={actionLocked}
                      onClick={() => {
                        void submitEnrollmentAction('cancel');
                      }}
                      className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      {submittingEnrollment === 'cancel'
                        ? '正在撤销…'
                        : '撤销准备'}
                    </GlassCapsule>
                  </div>
                </div>
              ) : (
                <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.18)] flex flex-col gap-1.5 min-w-0">
                  <div className="text-xs font-semibold text-[var(--text-primary)] break-words">
                    {enrollment.state === 'busy'
                      ? '稍后再接入'
                      : '当前安装仍需手动更新'}
                  </div>
                  <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words whitespace-pre-line">
                    {enrollmentMessage ||
                      topMessage ||
                      (enrollment.state === 'busy'
                        ? '当前有进行中的任务，请稍后刷新查看。'
                        : '当前安装方式暂不支持自动接入，请保持现有维护方式。')}
                  </p>
                </div>
              )
            ) : (
              <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.18)] flex flex-col gap-1.5 min-w-0">
                <div className="text-xs font-semibold text-[var(--text-primary)] break-words">
                  自动更新尚未启用
                </div>
                <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words whitespace-pre-line">
                  {topMessage ||
                    '当前服务器的更新配对已中断或尚未接入，请先在服务端完成接入或恢复配对后再重新检查。'}
                </p>
              </div>
            )
          ) : (
            <>
              {showTopMessage ? (
                <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words whitespace-pre-line">
                  {topMessage}
                </p>
              ) : null}

              {currentJob ? (
                <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.22)] flex flex-col gap-2 min-w-0">
                  <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      <span className="text-xs font-semibold text-[var(--text-primary)] break-words">
                        {isTerminalJob ? '最近一次更新结果' : '当前更新任务'}
                      </span>
                      <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke)]">
                        {getJobStatusLabel(currentJob)}
                      </span>
                      {currentJob.backup_verified ? (
                        <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[var(--soft)] text-[var(--text-primary)] border border-[rgba(var(--ink-rgb),0.2)]">
                          备份已校验
                        </span>
                      ) : null}
                    </div>
                    <span className="text-xs text-[var(--text-dim)] break-words">
                      目标版本{' '}
                      <strong className="font-semibold text-[var(--text-primary)]">
                        {currentJob.version?.trim() || '待确认'}
                      </strong>
                    </span>
                  </div>

                  {jobMessage ? (
                    <p className="text-xs text-[var(--text-primary)] leading-relaxed break-words whitespace-pre-line">
                      {jobMessage}
                    </p>
                  ) : null}

                  {isRestoredOrFailedJob ? (
                    <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                      {jobMessage ? null : '仍在使用原版本。'}系统不会自动重试。
                    </p>
                  ) : null}

                  {isRescueJob ? (
                    <p className="text-xs text-[var(--ink)] leading-relaxed break-words">
                      请先按上方提示恢复服务器，再点「刷新状态」。恢复前不能发起新的更新。
                    </p>
                  ) : null}

                  {currentJob.start_at?.trim() || currentJob.stop_at?.trim() ? (
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--text-dim)] min-w-0">
                      {currentJob.start_at?.trim() ? (
                        <span className="break-words">
                          预约开始 {currentJob.start_at.trim()}
                        </span>
                      ) : null}
                      {currentJob.stop_at?.trim() ? (
                        <span className="break-words">
                          预约结束 {currentJob.stop_at.trim()}
                        </span>
                      ) : null}
                      {zoneText ? (
                        <span className="break-words">（{zoneText}）</span>
                      ) : null}
                    </div>
                  ) : null}

                  {currentJob.can_reschedule || currentJob.can_cancel ? (
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      {currentJob.can_reschedule ? (
                        <GlassCapsule
                          size="sm"
                          edgeLight
                          disabled={actionLocked}
                          onClick={() => {
                            void submitAction(
                              currentJob.scheduled ? 'now' : 'tonight',
                            );
                          }}
                          className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {submittingAction === 'now' ||
                          submittingAction === 'tonight'
                            ? '提交中…'
                            : currentJob.scheduled
                              ? '改为立即执行'
                              : '改为今晚空闲'}
                        </GlassCapsule>
                      ) : null}

                      {currentJob.can_cancel ? (
                        <GlassCapsule
                          size="sm"
                          dim
                          disabled={actionLocked}
                          onClick={() => {
                            void submitAction('cancel');
                          }}
                          className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {submittingAction === 'cancel'
                            ? '取消中…'
                            : '取消任务'}
                        </GlassCapsule>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ) : null}

              {canCreateJob && availableKind === 'invalid' ? (
                <p className="text-xs text-[var(--text-dim)]" role="status">
                  还不能确认更新包，请刷新状态再试。当前版本可以继续使用。
                </p>
              ) : null}

              {canCreateJob && snapshot.available && availableKind !== null && availableKind !== 'invalid' ? (
                <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.18)] flex flex-col gap-2 min-w-0">
                  <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                    <span className="text-xs font-semibold text-[var(--text-primary)] break-words">
                      {isRetryFailedTarget
                        ? '上次未成功的版本'
                        : '发现可用新版本'}
                    </span>
                    <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke)] break-words">
                      {snapshot.available.version}
                    </span>
                  </div>

                  {isRetryFailedTarget ? (
                    <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                      可以等修复版发布，也可以在解决上次的问题后重试。
                    </p>
                  ) : changedPackageSameVersion ? (
                    <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                      版本号与上次相同，但安装包已换。请先查看更新说明。
                    </p>
                  ) : null}

                  {snapshot.available.notes?.trim() ? (
                    <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words whitespace-pre-line">
                      {snapshot.available.notes.trim()}
                    </p>
                  ) : null}

                  <div className="flex flex-wrap items-center gap-2 pt-0.5">
                    {isRetryFailedTarget ? (
                      <>
                        <GlassCapsule
                          size="sm"
                          edgeLight
                          disabled={actionLocked}
                          onClick={() => {
                            void submitAction('upgrade');
                          }}
                          className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {submittingAction === 'upgrade'
                            ? '正在提交…'
                            : '重试此版本'}
                        </GlassCapsule>

                        <GlassCapsule
                          size="sm"
                          dim
                          disabled={actionLocked}
                          onClick={() => {
                            void submitAction('schedule');
                          }}
                          className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {submittingAction === 'schedule'
                            ? '正在提交…'
                            : '今晚空闲时重试'}
                        </GlassCapsule>
                      </>
                    ) : (
                      <>
                        <PrimaryCta
                          size="sm"
                          disabled={actionLocked}
                          onClick={() => {
                            void submitAction('upgrade');
                          }}
                          className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {submittingAction === 'upgrade'
                            ? '正在提交…'
                            : '立即升级'}
                        </PrimaryCta>

                        <GlassCapsule
                          size="sm"
                          edgeLight
                          disabled={actionLocked}
                          onClick={() => {
                            void submitAction('schedule');
                          }}
                          className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {submittingAction === 'schedule'
                            ? '正在提交…'
                            : '今晚空闲时升级'}
                        </GlassCapsule>
                      </>
                    )}
                  </div>
                </div>
              ) : null}

              {canCreateJob && !snapshot.available && !currentJob && !showTopMessage ? (
                <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                  暂无可安装的新版。
                </p>
              ) : null}

              {canCreateJob && snapshot.rollback ? (
                <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.16)] flex flex-col gap-2 min-w-0">
                  <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                    <span className="text-xs font-semibold text-[var(--text-primary)] break-words">
                      上一版本
                    </span>
                    <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[var(--soft)] text-[var(--text-primary)] border border-[rgba(var(--ink-rgb),0.22)] break-words">
                      {snapshot.rollback.version}
                    </span>
                  </div>

                  <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                    回退前将再次校验兼容性，并保留新增数据。
                  </p>

                  {snapshot.rollback.notes?.trim() ? (
                    <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words whitespace-pre-line">
                      {snapshot.rollback.notes.trim()}
                    </p>
                  ) : null}

                  {!confirmRollback ? (
                    <div className="flex flex-wrap items-center gap-2 pt-0.5">
                      <GlassCapsule
                        size="sm"
                        dim
                        disabled={actionLocked}
                        onClick={() => setConfirmRollback(true)}
                        className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                      >
                        回退到此版本
                      </GlassCapsule>
                    </div>
                  ) : (
                    <div className="rounded-xl p-3 border border-[var(--stroke)] bg-[var(--soft)] flex flex-col gap-2 min-w-0">
                      <p className="text-xs text-[var(--text-primary)] leading-relaxed break-words">
                        确认将当前服务器回退到 {snapshot.rollback.version} 吗？系统将再次校验兼容性并保留新增数据，且需等待安全空闲后执行。
                      </p>
                      <div className="flex flex-wrap items-center gap-2">
                        <PrimaryCta
                          size="sm"
                          disabled={actionLocked}
                          onClick={() => {
                            void submitAction('rollback');
                          }}
                          className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          {submittingAction === 'rollback'
                            ? '正在提交…'
                            : '确认回退'}
                        </PrimaryCta>
                        <GlassCapsule
                          size="sm"
                          dim
                          disabled={actionLocked}
                          onClick={() => setConfirmRollback(false)}
                          className="max-w-full text-center disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          暂不回退
                        </GlassCapsule>
                      </div>
                    </div>
                  )}
                </div>
              ) : null}
            </>
          )}
        </>
      ) : null}
    </section>
  );
};
