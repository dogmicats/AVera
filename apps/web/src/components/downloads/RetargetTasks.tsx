import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  AlertTriangle,
  ArrowRight,
  ArrowRightLeft,
  Check,
  CheckCircle2,
  Folder,
  FolderOpen,
  Info,
  Loader2,
  Pause,
  RefreshCw,
  Settings,
  X,
} from 'lucide-react';
import { confirmRetargetTasks, previewRetargetTasks } from '@/api/downloads';
import type {
  Destination,
  DownloadProvider,
  DownloadTask,
  RetargetConfirmItem,
  RetargetConfirmResult,
  RetargetPreview,
  RetargetPreviewItem,
} from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { TaskFolderPicker } from './TaskFolderPicker';

export interface RetargetTasksProps {
  open: boolean;
  mode?: 'retarget' | 'recover';
  tasks: DownloadTask[];
  providers: DownloadProvider[];
  onClose: () => void;
  onRefresh: () => void;
  onOpenSettings: () => void;
}

const MAX_RETARGET_TASKS = 50;

interface MergedResultRow {
  task_id: string;
  heading: string;
  changed: boolean;
  source: 'changed' | 'confirm_rejected' | 'preview_ineligible';
  reason: string;
  oldRoute: string;
}

interface VerifiedResult {
  changed: number;
  rows: MergedResultRow[];
}

function isConcreteFolder(folder: Destination | null): folder is Destination {
  if (!folder) return false;
  const id = folder.id.trim();
  return Boolean(id) && id !== '0' && id !== '/';
}

function isConnectableProvider(p: DownloadProvider): boolean {
  const st = p.state.trim().toLowerCase();
  return st === 'ready' || st === 'waiting_quota' || st === 'waiting_space';
}

function serviceStateMeta(
  state: string,
  readyLabel = '已就绪',
): { label: string; tone: 'ink' | 'gold' | 'danger' | 'dim' } {
  switch (state.trim().toLowerCase()) {
    case 'ready':
      return { label: readyLabel, tone: 'ink' };
    case 'waiting_quota':
      return { label: '等待额度', tone: 'gold' };
    case 'waiting_space':
      return { label: '等待空间', tone: 'gold' };
    case 'waiting_login':
      return { label: '未连接', tone: 'gold' };
    case 'unavailable':
      return { label: '暂不可用', tone: 'danger' };
    default:
      return { label: state.trim() || '状态未知', tone: 'dim' };
  }
}

function taskStateLabel(state: string): string {
  switch (state.trim().toLowerCase()) {
    case 'queued':
      return '排队';
    case 'waiting_login':
      return '待登录';
    case 'waiting_destination':
      return '待选目录';
    case 'waiting_quota':
      return '等额度';
    case 'waiting_space':
      return '等空间';
    case 'waiting_resource':
      return '等资源';
    case 'sending':
      return '提交中';
    case 'submitted':
      return '已接收';
    case 'running':
      return '下载中';
    case 'downloaded':
      return '云端完成';
    case 'completed':
      return '已入库';
    case 'needs_review':
      return '待核对';
    case 'failed':
      return '失败';
    case 'cancelled':
      return '已取消';
    default:
      return state.trim() || '待确认';
  }
}

function formatProtocol(protocol: string): string {
  const p = protocol.trim().toLowerCase();
  if (p === 'ed2k') return 'ED2K';
  if (p === 'magnet') return '磁力';
  return protocol.trim();
}

function formatQuotaText(left?: number | null, total?: number | null): string {
  const hasLeft = typeof left === 'number' && Number.isFinite(left);
  const hasTotal = typeof total === 'number' && Number.isFinite(total);
  if (hasLeft && hasTotal) return `额度 ${left}/${total}`;
  if (hasLeft) return `剩余额度 ${left}`;
  return '';
}

function formatTaskHeading(title: string, canonicalKey: string): string {
  const t = title.trim();
  const k = canonicalKey.trim().replace(/^RESOURCE:[A-F0-9]{64}$/i, '');
  if (!t && !k) return '未命名任务';
  if (!k) return t;
  if (!t) return k;
  if (t.toLowerCase().includes(k.toLowerCase())) return t;
  return `${k} · ${t}`;
}

function badgeStyle(tone: 'ink' | 'gold' | 'danger' | 'dim') {
  if (tone === 'danger') {
    return {
      color: 'var(--danger)',
      borderColor: 'color-mix(in srgb, var(--danger) 42%, transparent)',
      backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
    };
  }
  if (tone === 'gold') {
    return {
      color: 'var(--gold)',
      borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
      backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
    };
  }
  return {
    color: tone === 'ink' ? 'var(--ink)' : 'var(--text-dim)',
    borderColor: 'var(--stroke)',
    backgroundColor: 'var(--card)',
  };
}

function validatePreviewResponse(res: RetargetPreview, expectedTasks: DownloadTask[]): boolean {
  if (!res || !Array.isArray(res.items) || res.items.length !== expectedTasks.length) {
    return false;
  }
  const expectedMap = new Map<string, number>();
  for (const t of expectedTasks) {
    expectedMap.set(t.task_id, t.revision);
  }
  const seen = new Set<string>();
  let eligibleCount = 0;
  for (const it of res.items) {
    if (!it || typeof it.task_id !== 'string' || seen.has(it.task_id)) return false;
    const expectedRev = expectedMap.get(it.task_id);
    if (expectedRev === undefined || it.revision !== expectedRev) return false;
    if (typeof it.eligible !== 'boolean') return false;
    if (it.eligible) {
      if (typeof it.proof !== 'string' || !it.proof.trim()) return false;
      eligibleCount += 1;
    }
    seen.add(it.task_id);
  }
  if (seen.size !== expectedMap.size) return false;
  if (typeof res.eligible !== 'number' || res.eligible !== eligibleCount) return false;
  return true;
}

function validateConfirmResponse(
  res: RetargetConfirmResult,
  sentItems: RetargetPreviewItem[],
): Map<string, RetargetConfirmItem> | null {
  if (!res || !Array.isArray(res.items) || res.items.length !== sentItems.length) {
    return null;
  }
  const sentIds = new Set(sentItems.map((it) => it.task_id));
  const resultMap = new Map<string, RetargetConfirmItem>();
  let changedCount = 0;
  for (const it of res.items) {
    if (
      !it ||
      typeof it.task_id !== 'string' ||
      !sentIds.has(it.task_id) ||
      resultMap.has(it.task_id) ||
      typeof it.changed !== 'boolean'
    ) {
      return null;
    }
    if (it.changed) changedCount += 1;
    resultMap.set(it.task_id, it);
  }
  if (resultMap.size !== sentIds.size) return null;
  if (typeof res.changed !== 'number' || res.changed !== changedCount) return null;
  return resultMap;
}

export function RetargetTasks({
  open,
  mode = 'retarget',
  tasks,
  providers,
  onClose,
  onRefresh,
  onOpenSettings,
}: RetargetTasksProps) {
  const isRecover = mode === 'recover';
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);

  const sessionKey = useMemo(() => {
    const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
    return `${accountKey}|${transportCfg.serverBase}`;
  }, [authUser, transportCfg]);

  const uniqueTasks = useMemo(() => {
    const limit = isRecover ? 1 : MAX_RETARGET_TASKS;
    const seen = new Set<string>();
    const list: DownloadTask[] = [];
    for (const t of tasks) {
      const id = t.task_id.trim();
      if (!id || seen.has(id)) continue;
      seen.add(id);
      list.push(t);
      if (list.length >= limit) break;
    }
    return list;
  }, [tasks, isRecover]);

  const connectableProviders = useMemo(
    () => providers.filter(isConnectableProvider),
    [providers],
  );

  const [selectedProviderId, setSelectedProviderId] = useState<string>('');
  const [selectedFolder, setSelectedFolder] = useState<Destination | null>(null);
  const [folderPickerOpen, setFolderPickerOpen] = useState(false);

  const [preview, setPreview] = useState<RetargetPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const [confirmStep, setConfirmStep] = useState(false);
  const [failureConfirmed, setFailureConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [confirmUncertain, setConfirmUncertain] = useState<string | null>(null);
  const [result, setResult] = useState<VerifiedResult | null>(null);

  const mountedRef = useRef(true);
  const seqRef = useRef(0);
  const lockRef = useRef(false);
  const prevSessionRef = useRef(sessionKey);
  const initKeyRef = useRef('');
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const previewAnchorRef = useRef<HTMLDivElement | null>(null);
  const bossRef = useRef(isBossMode);
  bossRef.current = isBossMode;
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const resetAll = useCallback(() => {
    seqRef.current += 1;
    lockRef.current = false;
    initKeyRef.current = '';
    setSelectedProviderId('');
    setSelectedFolder(null);
    setFolderPickerOpen(false);
    setPreview(null);
    setPreviewLoading(false);
    setPreviewError(null);
    setConfirmStep(false);
    setFailureConfirmed(false);
    setSubmitting(false);
    setConfirmUncertain(null);
    setResult(null);
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      seqRef.current += 1;
    };
  }, []);

  useEffect(() => {
    if (prevSessionRef.current !== sessionKey) {
      prevSessionRef.current = sessionKey;
      resetAll();
      if (open) onCloseRef.current();
    }
  }, [sessionKey, open, resetAll]);

  useEffect(() => {
    if (isBossMode || !authUser) {
      resetAll();
      if (open) onCloseRef.current();
    }
  }, [isBossMode, authUser, open, resetAll]);

  const taskSignature = useMemo(
    () => uniqueTasks.map((t) => `${t.task_id}:${t.revision}`).join('|'),
    [uniqueTasks],
  );

  useEffect(() => {
    if (!open || !authUser || isBossMode || uniqueTasks.length === 0) {
      resetAll();
      return;
    }
    const nextInitKey = `${sessionKey}|${mode}|${taskSignature}`;
    if (initKeyRef.current === nextInitKey) return;
    resetAll();
    initKeyRef.current = nextInitKey;
    const sharedProviderIds = new Set(
      uniqueTasks.map((t) => t.provider.trim()).filter(Boolean),
    );
    if (sharedProviderIds.size === 1) {
      const onlyId = Array.from(sharedProviderIds)[0];
      if (connectableProviders.some((p) => p.id === onlyId)) {
        setSelectedProviderId(onlyId);
        return;
      }
    }
    if (connectableProviders.length === 1) {
      setSelectedProviderId(connectableProviders[0].id);
    }
  }, [open, authUser, isBossMode, sessionKey, mode, taskSignature, connectableProviders, uniqueTasks, resetAll]);

  useEffect(() => {
    if (!open) return;
    const onVisibility = () => {
      if (document.hidden) {
        resetAll();
        onCloseRef.current();
      }
    };
    const onPageHide = () => {
      resetAll();
      onCloseRef.current();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || folderPickerOpen || lockRef.current) return;
      event.stopPropagation();
      if (confirmStep) {
        setConfirmStep(false);
      } else {
        resetAll();
        onCloseRef.current();
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', onPageHide);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', onPageHide);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [open, folderPickerOpen, confirmStep, resetAll]);

  // Auto-scroll to preview or top summary on step transitions.
  useEffect(() => {
    if (!open) return;
    if (confirmStep || result || confirmUncertain) {
      bodyRef.current?.scrollTo({ top: 0, behavior: 'auto' });
      return;
    }
    if (preview && !previewLoading) {
      previewAnchorRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }
  }, [open, preview, previewLoading, confirmStep, result, confirmUncertain]);

  const runPreview = useCallback(
    async (providerId: string, folder: Destination) => {
      if (
        !authUser ||
        bossRef.current ||
        document.hidden ||
        !providerId.trim() ||
        !isConcreteFolder(folder) ||
        uniqueTasks.length === 0
      ) {
        return;
      }
      const isSameSession = captureSession();
      const seq = ++seqRef.current;

      setPreviewLoading(true);
      setPreviewError(null);
      setPreview(null);
      setConfirmStep(false);
      setFailureConfirmed(false);
      setConfirmUncertain(null);
      setResult(null);

      try {
        const res = await previewRetargetTasks(
          providerId,
          folder.id,
          uniqueTasks.map((t) => ({ task_id: t.task_id, revision: t.revision })),
          isRecover ? { recover: true } : undefined,
        );
        if (!mountedRef.current || seq !== seqRef.current) return;
        if (!isSameSession() || bossRef.current || document.hidden) {
          resetAll();
          onCloseRef.current();
          return;
        }
        if (isRecover && res.recovery !== true) {
          setPreviewLoading(false);
          setPreviewError('服务端未确认允许修改此待核实任务，请先刷新列表核对状态。');
          return;
        }
        if (!validatePreviewResponse(res, uniqueTasks)) {
          setPreviewLoading(false);
          setPreviewError('预览结果与当前所选任务或版本不一致，请先刷新任务列表后再试。');
          return;
        }
        setPreview(res);
        setPreviewLoading(false);
      } catch {
        if (!mountedRef.current || seq !== seqRef.current || !isSameSession()) return;
        setPreviewLoading(false);
        setPreviewError('生成更换预览失败，请检查连接或先刷新任务列表后再试。');
      }
    },
    [authUser, captureSession, uniqueTasks, isRecover, resetAll],
  );

  const handleSelectProvider = (providerId: string) => {
    if (submitting || previewLoading || lockRef.current) return;
    if (providerId === selectedProviderId) return;
    seqRef.current += 1;
    setSelectedProviderId(providerId);
    setSelectedFolder(null);
    setPreview(null);
    setPreviewError(null);
    setConfirmStep(false);
    setFailureConfirmed(false);
    setConfirmUncertain(null);
    setResult(null);
  };

  const handleFolderPicked = (folder: Destination) => {
    if (!isConcreteFolder(folder) || !selectedProviderId) return;
    setFolderPickerOpen(false);
    setSelectedFolder(folder);
    setFailureConfirmed(false);
    void runPreview(selectedProviderId, folder);
  };

  const handleConfirm = async () => {
    if (
      !authUser ||
      bossRef.current ||
      !preview ||
      !selectedProviderId ||
      !isConcreteFolder(selectedFolder) ||
      submitting ||
      lockRef.current ||
      confirmUncertain
    ) {
      return;
    }
    if (isRecover && (!failureConfirmed || preview.recovery !== true)) {
      return;
    }
    if (!validatePreviewResponse(preview, uniqueTasks)) {
      setConfirmStep(false);
      setFailureConfirmed(false);
      setPreview(null);
      setPreviewError('当前预览与所选任务不一致，请刷新列表后重新预览。');
      return;
    }
    const eligibleItems = preview.items.filter((it) => it.eligible);
    if (eligibleItems.length === 0) return;

    const isSameSession = captureSession();
    const seq = ++seqRef.current;
    lockRef.current = true;
    setSubmitting(true);
    setConfirmUncertain(null);

    try {
      const res = await confirmRetargetTasks(
        selectedProviderId,
        selectedFolder.id,
        eligibleItems.map((it) => ({
          task_id: it.task_id,
          revision: it.revision,
          proof: it.proof,
        })),
        isRecover ? { recover: true, failureConfirmed: true } : undefined,
      );
      if (!mountedRef.current || seq !== seqRef.current) return;
      if (!isSameSession() || bossRef.current || document.hidden) {
        resetAll();
        onCloseRef.current();
        return;
      }

      const confirmMap = validateConfirmResponse(res, eligibleItems);
      if (!confirmMap) {
        setSubmitting(false);
        setConfirmStep(false);
        setConfirmUncertain('返回结果与提交条目不符，无法确认是否生效。请刷新核对原任务，勿重复提交。');
        pushToast('返回结果不符，请先刷新核对原任务', 'danger');
        return;
      }

      const rows: MergedResultRow[] = preview.items.map((it) => {
        const heading = formatTaskHeading(it.title, it.canonical_key);
        const oldRoute = `${it.service || '原服务'} → ${it.folder || '未选文件夹'}`;
        if (!it.eligible) {
          return {
            task_id: it.task_id,
            heading,
            changed: false,
            source: 'preview_ineligible',
            reason: it.reason.trim() || '预览时不可更换，已保留原状',
            oldRoute,
          };
        }
        const confirmed = confirmMap.get(it.task_id)!;
        return {
          task_id: it.task_id,
          heading,
          changed: confirmed.changed,
          source: confirmed.changed ? 'changed' : 'confirm_rejected',
          reason:
            confirmed.reason?.trim() ||
            (confirmed.changed ? '' : '提交时任务状态已变化，未修改'),
          oldRoute,
        };
      });

      const unchangedCount = rows.length - res.changed;
      setResult({ changed: res.changed, rows });
      setConfirmStep(false);
      setSubmitting(false);
      onRefresh();

      if (res.changed > 0 && unchangedCount === 0) {
        pushToast(
          isRecover
            ? '已保留原回执并重新排队。目录和额度就绪后按原授权继续。'
            : `已更换 ${res.changed} 笔`,
          'accent',
        );
      } else if (res.changed > 0) {
        pushToast(`已更换 ${res.changed} 笔，未修改 ${unchangedCount} 笔`, 'info');
      } else {
        pushToast('未修改任何任务，请查看原因并刷新核对', 'danger');
      }
    } catch {
      if (!mountedRef.current || seq !== seqRef.current || !isSameSession()) return;
      setSubmitting(false);
      setConfirmStep(false);
      setConfirmUncertain('请求超时或回执未明，系统不会自动重试。请先刷新核对原任务，再重新预览。');
      pushToast('未能确认更换结果，请先刷新核对原任务', 'danger');
    } finally {
      lockRef.current = false;
    }
  };

  if (!open || !authUser || isBossMode || uniqueTasks.length === 0) return null;

  const selectedProvider = providers.find((p) => p.id === selectedProviderId) ?? null;
  const eligiblePreviewItems = preview ? preview.items.filter((it) => it.eligible) : [];
  const ineligibleCount = preview ? preview.items.length - eligiblePreviewItems.length : 0;
  const previewTargetMeta = preview ? serviceStateMeta(preview.state, '已就绪') : null;
  const previewQuota = preview ? formatQuotaText(preview.quota_left, preview.quota_total) : '';

  const handleClose = () => {
    if (submitting || lockRef.current) return;
    resetAll();
    onClose();
  };

  const renderPreviewRows = (items: RetargetPreviewItem[], targetService: string, targetFolder: string) => (
    <ul className="space-y-1.5">
      {items.map((it) => {
        const heading = formatTaskHeading(it.title, it.canonical_key);
        const proto = formatProtocol(it.protocol);
        const oldRoute = `${it.service || '原服务'} → ${it.folder || '未选文件夹'}`;
        return (
          <li
            key={it.task_id}
            className="rounded-xl border px-2.5 py-2 space-y-1"
            style={
              it.eligible
                ? { borderColor: 'var(--stroke)', backgroundColor: 'var(--soft)' }
                : {
                    borderColor: 'color-mix(in srgb, var(--danger) 35%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--danger) 6%, transparent)',
                  }
            }
          >
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-medium text-[var(--ink)] break-words min-w-0">
                {heading}
              </span>
              <div className="flex flex-wrap items-center gap-1 shrink-0">
                {proto && (
                  <span className="rounded border border-[var(--stroke)] bg-[var(--card)] px-1.5 py-0.5 text-[10px] text-[var(--text-dim)]">
                    {proto}
                  </span>
                )}
                <span className="rounded border border-[var(--stroke)] bg-[var(--card)] px-1.5 py-0.5 text-[10px] text-[var(--text-dim)]">
                  {taskStateLabel(it.state)}
                </span>
                {it.paused && (
                  <span className="inline-flex items-center gap-0.5 rounded border border-[var(--stroke)] bg-[var(--card)] px-1.5 py-0.5 text-[10px] text-[var(--text-dim)]">
                    <Pause className="h-2.5 w-2.5" />
                    <span>暂停</span>
                  </span>
                )}
                <span
                  className="rounded-full border px-1.5 py-0.5 text-[10px] font-medium"
                  style={badgeStyle(it.eligible ? 'gold' : 'danger')}
                >
                  {it.eligible ? '可改' : '不可改'}
                </span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1 text-[11px] text-[var(--text-dim)] break-words">
              <span>{oldRoute}</span>
              {it.eligible && (
                <>
                  <ArrowRight className="h-3 w-3 shrink-0 text-[var(--gold)]" />
                  <span className="text-[var(--text-primary)]">
                    {targetService} → {targetFolder}
                  </span>
                </>
              )}
            </div>

            {it.reason?.trim() && (
              <p
                className="text-[11px] break-words"
                style={{ color: it.eligible ? 'var(--gold)' : 'var(--danger)' }}
              >
                {it.reason.trim()}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );

  const dialogNode = (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4">
      <div
        aria-hidden="true"
        onClick={handleClose}
        className="fixed inset-0 bg-[var(--bg-root)] opacity-80"
      />

      <dialog
        open
        aria-modal="true"
        aria-labelledby="retarget-tasks-dialog-title"
        className="relative z-10 m-0 flex max-h-[92vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-0 text-[var(--text-primary)] shadow-2xl"
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-2 border-b border-[var(--stroke)] px-3.5 py-3 sm:px-4">
          <div className="min-w-0 space-y-0.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <h3
                id="retarget-tasks-dialog-title"
                className="text-sm font-semibold text-[var(--ink)] sm:text-base"
              >
                {isRecover
                  ? result
                    ? '修改结果'
                    : confirmStep
                      ? '确认修改任务'
                      : '修改任务'
                  : result
                    ? '更换结果'
                    : confirmStep
                      ? '确认更换网盘或目录'
                      : '更换接收网盘或目录'}
              </h3>
              {!isRecover && (
                <span className="rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-0.5 text-[11px] text-[var(--text-dim)] tabular-nums">
                  {uniqueTasks.length} 笔
                </span>
              )}
            </div>
            <p className="text-[11px] text-[var(--text-dim)] break-words">
              {isRecover
                ? '只修改这笔云端任务，原回执会保留。不会更改默认去向。'
                : '仅调整接收链接的云端网盘文件夹，并非取回本地。'}
            </p>
          </div>
          <button
            type="button"
            disabled={submitting}
            aria-label="关闭更换弹窗"
            onClick={handleClose}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-[var(--text-dim)] disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div ref={bodyRef} className="flex-1 overflow-y-auto px-3.5 py-3 space-y-3 text-xs sm:px-4">
          {/* 1) Result View (includes preview-ineligible + confirm-time unchanged + changed) */}
          {result ? (
            <div className="space-y-2.5">
              {(() => {
                const unchangedRows = result.rows.filter((r) => !r.changed);
                const previewSkipped = unchangedRows.filter((r) => r.source === 'preview_ineligible').length;
                const confirmRejected = unchangedRows.filter((r) => r.source === 'confirm_rejected').length;
                return (
                  <div
                    className="flex items-start gap-2 rounded-xl border px-3 py-2.5"
                    style={
                      result.changed > 0 && unchangedRows.length === 0
                        ? badgeStyle('gold')
                        : { borderColor: 'var(--stroke)', backgroundColor: 'var(--soft)' }
                    }
                  >
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[var(--gold)]" />
                    <div className="min-w-0 space-y-0.5">
                      <p className="font-semibold text-[var(--ink)]">
                        {isRecover && result.changed > 0 && unchangedRows.length === 0
                          ? '已保留原回执并重新排队。目录和额度就绪后按原授权继续。'
                          : `已更换 ${result.changed} 笔${unchangedRows.length > 0 ? ` · 未修改 ${unchangedRows.length} 笔` : ''}`}
                      </p>
                      {unchangedRows.length > 0 && (
                        <p className="text-[11px] text-[var(--text-dim)]">
                          {previewSkipped > 0 ? `预览不可改 ${previewSkipped} 笔` : ''}
                          {previewSkipped > 0 && confirmRejected > 0 ? '，' : ''}
                          {confirmRejected > 0 ? `提交时状态变化 ${confirmRejected} 笔` : ''}
                          （均已保留原任务）
                        </p>
                      )}
                      {preview && (
                        <p className="text-[11px] text-[var(--text-dim)] break-words">
                          目标：{preview.service} → {preview.folder}
                        </p>
                      )}
                    </div>
                  </div>
                );
              })()}

              <ul className="space-y-1.5">
                {result.rows.map((row) => (
                  <li
                    key={row.task_id}
                    className="rounded-xl border px-2.5 py-2 space-y-0.5"
                    style={
                      row.changed
                        ? { borderColor: 'var(--stroke)', backgroundColor: 'var(--soft)' }
                        : {
                            borderColor: 'color-mix(in srgb, var(--danger) 35%, transparent)',
                            backgroundColor: 'color-mix(in srgb, var(--danger) 6%, transparent)',
                          }
                    }
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <span className="font-medium text-[var(--ink)] break-words min-w-0">
                        {row.heading}
                      </span>
                      <span
                        className="shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium"
                        style={badgeStyle(row.changed ? 'gold' : 'danger')}
                      >
                        {row.changed
                          ? '已更换'
                          : row.source === 'preview_ineligible'
                            ? '预览不可改'
                            : '提交未改'}
                      </span>
                    </div>
                    <div className="text-[11px] text-[var(--text-dim)] break-words">
                      {row.changed && preview
                        ? `${row.oldRoute} → ${preview.service} → ${preview.folder}`
                        : `保留原去向：${row.oldRoute}`}
                    </div>
                    {row.reason && (
                      <p
                        className="text-[11px] break-words"
                        style={{ color: row.changed ? 'var(--text-dim)' : 'var(--danger)' }}
                      >
                        {row.reason}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ) : confirmUncertain ? (
            /* 2) Uncertain / Mismatched Confirm Result (no auto-retry, go refresh) */
            <div
              role="alert"
              className="flex items-start gap-2 rounded-xl border px-3.5 py-3"
              style={badgeStyle('danger')}
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <p className="leading-relaxed break-words">{confirmUncertain}</p>
            </div>
          ) : confirmStep && preview ? (
            /* 3) Secondary Confirm Step: editable picker collapsed, top target + rules + all items immediately visible */
            <div className="space-y-2.5">
              <div
                className="rounded-xl border px-3 py-2.5 space-y-1.5"
                style={badgeStyle('gold')}
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="font-semibold text-[var(--ink)] break-words">
                    目标：{preview.service} → {preview.folder}
                  </span>
                  <div className="flex flex-wrap items-center gap-1">
                    {previewTargetMeta && (
                      <span
                        className="rounded-full border px-2 py-0.5 text-[10px] font-medium"
                        style={badgeStyle(previewTargetMeta.tone)}
                      >
                        {previewTargetMeta.label}
                      </span>
                    )}
                    {previewQuota && (
                      <span className="rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-[10px] text-[var(--text-dim)] tabular-nums">
                        {previewQuota}
                      </span>
                    )}
                  </div>
                </div>
                <p className="text-[11px] leading-snug text-[var(--text-primary)]">
                  {`将更换 ${eligiblePreviewItems.length} 笔${ineligibleCount > 0 ? `（跳过 ${ineligibleCount} 笔不可改）` : ''}。暂停任务保持暂停，未暂停按原授权继续（无额度则等待）；不改默认、下一批及其他规则，不会自动换盘。`}
                </p>
              </div>

              {renderPreviewRows(preview.items, preview.service, preview.folder)}
            </div>
          ) : (
            /* 4) Pick Provider + Browse Folder + Preview */
            <>
              <div className="space-y-1.5">
                <div className="font-medium text-[var(--ink)]">1. 选择接收网盘</div>

                {connectableProviders.length === 0 ? (
                  <div
                    className="flex flex-col gap-2 rounded-xl border px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between"
                    style={badgeStyle('gold')}
                  >
                    <p className="text-[var(--text-primary)] leading-snug">
                      暂无已连接的接收网盘，请先在服务设置连接账号。
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        resetAll();
                        onClose();
                        onOpenSettings();
                      }}
                      className="inline-flex min-h-[34px] shrink-0 items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 py-1 text-xs font-semibold text-[var(--bg-root)]"
                    >
                      <Settings className="h-3.5 w-3.5" />
                      <span>前往服务设置连接</span>
                    </button>
                  </div>
                ) : (
                  <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2" role="radiogroup" aria-label="目标接收网盘">
                    {providers.map((p) => {
                      const selectable = isConnectableProvider(p);
                      const checked = selectedProviderId === p.id;
                      const stMeta = serviceStateMeta(p.state, '已连接');
                      const quota = formatQuotaText(p.quota_left, p.quota_total);
                      const defaultBound = p.destinations
                        .filter((d) => !d.custom && d.name.trim())
                        .map((d) => d.name.trim());

                      return (
                        <button
                          key={p.id}
                          type="button"
                          role="radio"
                          aria-checked={checked}
                          disabled={!selectable || submitting || previewLoading}
                          onClick={() => handleSelectProvider(p.id)}
                          className="flex items-start gap-2 rounded-xl border px-2.5 py-2 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50"
                          style={
                            checked
                              ? {
                                  borderColor: 'var(--gold)',
                                  backgroundColor:
                                    'color-mix(in srgb, var(--gold) 12%, transparent)',
                                }
                              : { borderColor: 'var(--stroke)', backgroundColor: 'var(--soft)' }
                          }
                        >
                          <span
                            className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border"
                            style={
                              checked
                                ? {
                                    borderColor: 'var(--gold)',
                                    backgroundColor: 'var(--gold)',
                                    color: 'var(--bg-root)',
                                  }
                                : { borderColor: 'var(--stroke)', backgroundColor: 'var(--card)' }
                            }
                          >
                            {checked && <Check className="h-3 w-3" />}
                          </span>

                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-semibold text-[var(--ink)] break-words">
                                {p.name || p.id}
                              </span>
                              <span
                                className="rounded-full border px-1.5 py-0.5 text-[10px] font-medium"
                                style={badgeStyle(stMeta.tone)}
                              >
                                {stMeta.label}
                              </span>
                              {quota && (
                                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                                  {quota}
                                </span>
                              )}
                            </div>
                            <div className="truncate text-[11px] text-[var(--text-dim)]">
                              {defaultBound.length > 0
                                ? `默认：${defaultBound[0]}`
                                : selectable
                                  ? '未绑默认目录，可单独选文件夹'
                                  : '需先连接账号'}
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              {connectableProviders.length > 0 && (
                <div className="space-y-1.5">
                  <div className="font-medium text-[var(--ink)]">2. 选择目标文件夹</div>
                  <div className="flex flex-col gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-2 sm:flex-row sm:items-center sm:justify-between">
                    <div className="flex items-center gap-2 min-w-0">
                      <Folder className="h-4 w-4 shrink-0 text-[var(--gold)]" />
                      <span
                        className="truncate"
                        style={selectedFolder ? { color: 'var(--ink)' } : { color: 'var(--text-dim)' }}
                      >
                        {selectedFolder
                          ? selectedFolder.name
                          : selectedProvider
                            ? '请点选具体文件夹（不支持根目录或手输）'
                            : '请先选择接收网盘'}
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={!selectedProvider || submitting || previewLoading}
                      onClick={() => setFolderPickerOpen(true)}
                      className="inline-flex min-h-[34px] shrink-0 items-center justify-center gap-1.5 rounded-lg border px-3 py-1 text-xs font-medium text-[var(--gold)] disabled:cursor-not-allowed disabled:opacity-45"
                      style={badgeStyle('gold')}
                    >
                      <FolderOpen className="h-3.5 w-3.5" />
                      <span>{selectedFolder ? '重新浏览选择文件夹' : '浏览选择文件夹'}</span>
                    </button>
                  </div>
                </div>
              )}

              {previewLoading && (
                <div className="flex items-center justify-center gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-5 text-[var(--text-dim)]">
                  <Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" />
                  <span>正在核验更换预览…</span>
                </div>
              )}

              {previewError && (
                <div
                  role="alert"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2.5"
                  style={badgeStyle('danger')}
                >
                  <span className="inline-flex items-start gap-1.5 min-w-0">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span className="break-words">{previewError}</span>
                  </span>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() => {
                        onRefresh();
                        resetAll();
                        onClose();
                      }}
                      className="underline"
                    >
                      刷新列表
                    </button>
                    {selectedProviderId && isConcreteFolder(selectedFolder) && (
                      <button
                        type="button"
                        onClick={() => void runPreview(selectedProviderId, selectedFolder)}
                        className="inline-flex items-center gap-1 underline"
                      >
                        <RefreshCw className="h-3 w-3" />
                        <span>重试</span>
                      </button>
                    )}
                  </div>
                </div>
              )}

              {preview && !previewLoading && (
                <div ref={previewAnchorRef} className="space-y-2.5 pt-1">
                  <div className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 py-2.5 space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <span className="font-semibold text-[var(--ink)] break-words">
                        目标：{preview.service} → {preview.folder}
                      </span>
                      <div className="flex flex-wrap items-center gap-1">
                        {previewTargetMeta && (
                          <span
                            className="rounded-full border px-2 py-0.5 text-[10px] font-medium"
                            style={badgeStyle(previewTargetMeta.tone)}
                          >
                            {previewTargetMeta.label}
                          </span>
                        )}
                        {previewQuota && (
                          <span className="rounded-full border border-[var(--stroke)] bg-[var(--card)] px-2 py-0.5 text-[10px] text-[var(--text-dim)] tabular-nums">
                            {previewQuota}
                          </span>
                        )}
                      </div>
                    </div>

                    {isRecover ? (
                      <div className="space-y-2">
                        <div
                          className="flex items-start gap-1.5 rounded-lg border px-2.5 py-2 text-[11px] leading-snug"
                          style={badgeStyle('danger')}
                        >
                          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                          <span>
                            原网盘可能仍在处理，重复提交会占用额度。若不确定，请先核对状态。
                          </span>
                        </div>
                        {eligiblePreviewItems.length > 0 && (
                          <label className="flex items-start gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-2 text-xs text-[var(--ink)] cursor-pointer">
                            <input
                              type="checkbox"
                              checked={failureConfirmed}
                              disabled={submitting || previewLoading}
                              onChange={(e) => setFailureConfirmed(e.target.checked)}
                              className="mt-0.5 h-4 w-4 shrink-0"
                            />
                            <span className="leading-snug">
                              我已在原网盘确认任务添加失败或已取消
                            </span>
                          </label>
                        )}
                      </div>
                    ) : (
                      <div className="flex items-start gap-1.5 text-[11px] text-[var(--text-dim)] leading-snug">
                        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--gold)]" />
                        <span>
                          可改 <strong className="text-[var(--ink)]">{eligiblePreviewItems.length}</strong> 笔
                          {ineligibleCount > 0 ? `，不可改 ${ineligibleCount} 笔（保留原状）` : ''}。
                          暂停保持暂停，未暂停按原授权继续（无额度则等待）；不改默认或下一批，不会自动换盘。
                        </span>
                      </div>
                    )}
                  </div>

                  {renderPreviewRows(preview.items, preview.service, preview.folder)}
                </div>
              )}
            </>
          )}
        </div>

        {/* Footer */}
        <div className="border-t border-[var(--stroke)] bg-[var(--soft)] px-3.5 py-2.5 sm:px-4">
          {result ? (
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                type="button"
                onClick={() => {
                  onRefresh();
                  resetAll();
                  onClose();
                }}
                className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-4 py-1.5 text-xs font-semibold text-[var(--bg-root)]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                <span>刷新核对并关闭</span>
              </button>
            </div>
          ) : confirmUncertain ? (
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                type="button"
                onClick={() => {
                  onRefresh();
                  resetAll();
                  onClose();
                }}
                className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-4 py-1.5 text-xs font-semibold text-[var(--bg-root)]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                <span>刷新核对并关闭</span>
              </button>
            </div>
          ) : (
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-end">
              <button
                type="button"
                disabled={submitting}
                onClick={() => {
                  if (confirmStep) {
                    setConfirmStep(false);
                  } else {
                    handleClose();
                  }
                }}
                className="inline-flex min-h-[36px] items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-4 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50"
              >
                {confirmStep ? '返回修改' : '取消'}
              </button>

              {preview && eligiblePreviewItems.length > 0 && (
                <button
                  type="button"
                  disabled={
                    submitting ||
                    previewLoading ||
                    (isRecover && !failureConfirmed)
                  }
                  onClick={() => {
                    if (!confirmStep && !isRecover) {
                      setConfirmStep(true);
                    } else {
                      void handleConfirm();
                    }
                  }}
                  className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-4 py-1.5 text-xs font-semibold text-[var(--bg-root)] disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {submitting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ArrowRightLeft className="h-3.5 w-3.5" />
                  )}
                  <span>
                    {submitting
                      ? isRecover
                        ? '修改中…'
                        : '更换中…'
                      : isRecover
                        ? '确认修改并重新排队'
                        : confirmStep
                          ? `确认更换（${eligiblePreviewItems.length} 笔）`
                          : `下一步：更换 ${eligiblePreviewItems.length} 笔`}
                  </span>
                </button>
              )}
            </div>
          )}
        </div>
      </dialog>

      {/* Reused folder picker (concrete non-root folder only; never touches default destination) */}
      {selectedProvider && (
        <TaskFolderPicker
          open={folderPickerOpen && !isBossMode}
          providerId={selectedProvider.id}
          providerName={selectedProvider.name || selectedProvider.id}
          title="选择接收链接的网盘文件夹"
          subtitle="仅用于本次更换的这些任务，不会改动默认保存目录。"
          confirmLabel="选定此文件夹"
          busy={previewLoading || submitting}
          onSelect={handleFolderPicked}
          onClose={() => setFolderPickerOpen(false)}
        />
      )}
    </div>
  );

  return typeof document !== 'undefined' ? createPortal(dialogNode, document.body) : dialogNode;
}
