import React, { useCallback, useEffect, useRef, useState } from 'react';
import { transport } from '@/adapters/transport';
import { GlassCapsule, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';

const SERVER_UPDATE_PATH = '/api/v1/update/server';
const GET_TIMEOUT_MS = 10000;
const POST_TIMEOUT_MS = 15000;
const POLL_INTERVAL_MS = 5000;
const VERIFY_INITIAL_DELAY_MS = 1500;

interface UpdateTargetInfo {
  target: string;
  version: string;
  notes: string;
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

const WAITING_JOB_STATES = new Set(['scheduled', 'waiting']);
const RESTORING_JOB_STATES = new Set(['restoring']);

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

export const ServerUpdatePanel: React.FC = () => {
  const [viewMode, setViewMode] = useState<ViewMode>('loading');
  const [snapshot, setSnapshot] = useState<ServerUpdateSnapshot | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [submittingAction, setSubmittingAction] = useState<ServerUpdateAction | null>(null);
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
  const isRescueJob = currentJob !== null && currentJobState === 'rescue';
  const isActiveJob = currentJob !== null && !isTerminalJob && !isRescueJob;
  const canCreateJob = Boolean(snapshot?.paired) && !isActiveJob && !isRescueJob;
  const shouldPollJob = Boolean(snapshot?.paired) && isActiveJob;

  const shouldPoll =
    viewMode !== 'hidden' &&
    viewMode !== 'unsupported' &&
    viewMode !== 'loading' &&
    submittingAction === null &&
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
        if (!existingAllowsCreate || !current.available) return;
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

  const actionLocked = submittingAction !== null || notice !== null;
  const zoneText = snapshot?.zone?.trim() ?? '';
  const nightText = snapshot?.night?.trim() ?? '';
  const currentVersion = snapshot?.current?.trim() ?? '';
  const topMessage = snapshot?.message?.trim() ?? '';
  const jobMessage = currentJob?.message?.trim() ?? '';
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
                尚未接入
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
          disabled={refreshing || submittingAction !== null}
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
            <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.18)] flex flex-col gap-1.5 min-w-0">
              <div className="text-xs font-semibold text-[var(--text-primary)] break-words">
                自动更新尚未启用
              </div>
              <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words whitespace-pre-line">
                {topMessage ||
                  '当前服务器的更新配对已中断或尚未接入，请先在服务端完成接入或恢复配对后再重新检查。'}
              </p>
            </div>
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

              {canCreateJob && snapshot.available ? (
                <div className="rounded-xl p-3 bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.18)] flex flex-col gap-2 min-w-0">
                  <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                    <span className="text-xs font-semibold text-[var(--text-primary)] break-words">
                      发现可用新版本
                    </span>
                    <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[var(--stroke)] break-words">
                      {snapshot.available.version}
                    </span>
                  </div>

                  {snapshot.available.notes?.trim() ? (
                    <p className="text-xs text-[var(--text-dim)] leading-relaxed break-words whitespace-pre-line">
                      {snapshot.available.notes.trim()}
                    </p>
                  ) : null}

                  <div className="flex flex-wrap items-center gap-2 pt-0.5">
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
