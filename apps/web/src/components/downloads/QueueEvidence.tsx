import { useEffect, useId, useRef, useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Clock,
  Info,
  Loader2,
  X,
} from 'lucide-react';
import type {
  QueueAlert,
  RemoteCancelCapability,
  RemoteCancelStatus,
  TaskObservation,
} from '@/api/downloads';

export function formatUnixSeconds(ts: number | null | undefined): string {
  if (typeof ts !== 'number' || !Number.isFinite(ts) || ts <= 0) return '';
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getMonth() + 1}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export function getRemoteCancelButtonLabel(scope: RemoteCancelCapability['scope']): string {
  return scope === 'intermediate' ? '取消中间服务任务' : '取消网盘任务';
}

export function QueueAlertPanel({
  alerts,
  activeQueueKey,
  filteredTotal,
  disabled,
  resolveProviderName,
  onSelectQueue,
  onClearQueue,
}: {
  alerts: QueueAlert[];
  activeQueueKey: string | null;
  filteredTotal: number;
  disabled: boolean;
  resolveProviderName: (providerId: string) => string;
  onSelectQueue: (queueKey: string) => void;
  onClearQueue: () => void;
}) {
  if (alerts.length === 0 && !activeQueueKey) return null;

  return (
    <div role="region" aria-label="队列占用提醒" className="space-y-2">
      {alerts.map((alert) => {
        const serviceName = resolveProviderName(alert.provider);
        const observedLabel = formatUnixSeconds(alert.observed_at);
        const capacityText =
          Number.isFinite(alert.capacity) && alert.capacity > 0
            ? `${alert.occupied}/${alert.capacity}`
            : `${alert.occupied}/—`;
        const isSelected = activeQueueKey === alert.key;

        return (
          <div
            key={alert.key}
            className="flex flex-col gap-2.5 rounded-xl border px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
            style={{
              borderColor: isSelected
                ? 'var(--gold)'
                : 'color-mix(in srgb, var(--gold) 42%, transparent)',
              backgroundColor: 'color-mix(in srgb, var(--gold) 9%, transparent)',
              color: 'var(--text-primary)',
            }}
          >
            <div className="flex items-start gap-2 min-w-0">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--gold)]" />
              <div className="min-w-0 space-y-1">
                <p className="font-semibold text-[var(--ink)] break-words">
                  {serviceName} 暂时没有空位
                </p>
                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[var(--text-primary)] tabular-nums">
                  <span>{alert.waiting} 笔在排队</span>
                  <span>{alert.stalled} 笔长时间无进展</span>
                  <span>正在使用 {capacityText} 个位置</span>
                </div>
                {isSelected && <p>仅显示相关的 {filteredTotal} 笔任务</p>}
                {observedLabel && (
                  <p className="inline-flex items-center gap-1 text-[11px] text-[var(--text-dim)] tabular-nums">
                    <Clock className="h-3 w-3 shrink-0" />
                    <span>核对时间 {observedLabel}</span>
                  </p>
                )}
              </div>
            </div>

            <button
              type="button"
              disabled={disabled}
              onClick={() =>
                isSelected ? onClearQueue() : onSelectQueue(alert.key)
              }
              className="inline-flex min-h-[34px] w-full shrink-0 items-center justify-center rounded-lg border px-3 py-1.5 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
              style={
                isSelected
                  ? {
                      borderColor: 'var(--stroke)',
                      backgroundColor: 'var(--card)',
                      color: 'var(--text-primary)',
                    }
                  : {
                      borderColor: 'color-mix(in srgb, var(--gold) 48%, transparent)',
                      backgroundColor: 'var(--card)',
                      color: 'var(--gold)',
                    }
              }
            >
              {isSelected ? '返回全部任务' : '查看相关任务'}
            </button>
          </div>
        );
      })}


    </div>
  );
}

export function TaskObservationEvidence({
  observation,
  cancelStatus,
  hasServerReason,
}: {
  observation?: TaskObservation;
  cancelStatus?: RemoteCancelStatus;
  hasServerReason: boolean;
}) {
  const [open, setOpen] = useState(false);
  const detailsId = useId();

  if (!observation && (!cancelStatus || hasServerReason)) return null;

  const cancelNote =
    cancelStatus === 'pending'
      ? '远端已接受取消请求，当前仅允许核对状态，不保证已释放空位。'
      : cancelStatus === 'unknown'
        ? '远端取消结果暂不明确，当前仅允许核对状态，不可推断已释放空位。'
        : cancelStatus === 'confirmed'
          ? '远端已确认取消，未删除已有文件，不能据此推断已释放空位。'
          : '';

  const observationNote = hasServerReason ? '' : observation?.status === 'stalled'
    ? '已降低核对频率，网盘仍可继续下载。'
    : observation?.status === 'unknown' ? '暂时无法核实，请稍后再查。' : '';

  const roleLabel =
    observation?.queue_role === 'occupied'
      ? '正在执行'
      : observation?.queue_role === 'waiting'
        ? '等待队列空位'
        : '';

  const evidenceWarnings: string[] = [];
  if (observation) {
    if (!observation.capacity_known) {
      evidenceWarnings.push('暂时读不到这个服务的实际占用。');
    }
    if (observation.status === 'unknown' || observation.last_success_at === null) {
      evidenceWarnings.push('暂时没有可用的进度记录。');
    }
    if (observation.status === 'stalled' && observation.last_progress_at === null) {
      evidenceWarnings.push('还没看到进度变化，任务可能仍在运行。');
    }
  }

  return (
    <div className="space-y-1.5 text-xs">
      {cancelNote && (
        <div className="flex items-start gap-1.5 text-[var(--text-primary)] leading-relaxed">
          <Info
            className="mt-0.5 h-3.5 w-3.5 shrink-0"
            style={{
              color: cancelStatus === 'unknown' ? 'var(--danger)' : 'var(--gold)',
            }}
          />
          <p className="min-w-0 break-words">{cancelNote}</p>
        </div>
      )}

      {observation && (
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-1.5">
              {roleLabel && (
                <span className="inline-flex items-center rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-primary)]">
                  {roleLabel}
                </span>
              )}
              {observationNote && (
                <span className="min-w-0 text-[var(--text-dim)] leading-relaxed break-words">
                  {observationNote}
                </span>
              )}

            </div>

            <button
              type="button"
              aria-expanded={open}
              aria-controls={detailsId}
              onClick={() => setOpen((prev) => !prev)}
              className="inline-flex min-h-[28px] shrink-0 items-center gap-1 rounded-md border border-[var(--stroke)] bg-[var(--soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
            >
              <span>{open ? '收起核对记录' : '查看核对记录'}</span>
              {open ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
          </div>

          {open && (
            <div
              id={detailsId}
              className="space-y-2 border-t border-[var(--stroke)] pt-2 text-[11px] text-[var(--text-dim)]"
            >
              <dl className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2 tabular-nums">
                <div className="flex items-baseline justify-between gap-2">
                  <dt className="shrink-0">最近进展</dt>
                  <dd className="text-right text-[var(--text-primary)]">
                    {formatUnixSeconds(observation.last_progress_at) || '暂无进展记录'}
                  </dd>
                </div>
                <div className="flex items-baseline justify-between gap-2">
                  <dt className="shrink-0">最近核实成功</dt>
                  <dd className="text-right text-[var(--text-primary)]">
                    {formatUnixSeconds(observation.last_success_at) || '暂未成功核实'}
                  </dd>
                </div>
                <div className="flex items-baseline justify-between gap-2">
                  <dt className="shrink-0">上次核对</dt>
                  <dd className="text-right text-[var(--text-primary)]">
                    {formatUnixSeconds(observation.checked_at) || '尚未核对'}
                  </dd>
                </div>
                <div className="flex items-baseline justify-between gap-2">
                  <dt className="shrink-0">下次核对</dt>
                  <dd className="text-right text-[var(--text-primary)]">
                    {formatUnixSeconds(observation.next_check_at) || '待安排'}
                  </dd>
                </div>
              </dl>

              {evidenceWarnings.length > 0 && (
                <div className="space-y-1 rounded-md border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1.5">
                  {evidenceWarnings.map((warning) => (
                    <p key={warning} className="leading-relaxed break-words">
                      {warning}
                    </p>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function RemoteCancelDialog({
  scope,
  taskLabel,
  providerLabel,
  busy,
  onConfirm,
  onClose,
}: {
  scope: RemoteCancelCapability['scope'];
  taskLabel: string;
  providerLabel: string;
  busy: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const titleId = useId();
  const descId = useId();
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);
  const [armed, setArmed] = useState(false);

  const dialogRef = useRef<HTMLDialogElement | null>(null);
  useEffect(() => {
    const dlg = dialogRef.current;
    const previous = document.activeElement;
    dlg?.showModal();
    cancelBtnRef.current?.focus();
    // On a touch screen the newly opened action may land right under a second tap.
    const arm = window.setTimeout(() => setArmed(true), 450);
    return () => {
      window.clearTimeout(arm);
      dlg?.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);

  const isIntermediate = scope === 'intermediate';
  const heading = isIntermediate ? '取消中间服务上的这笔任务？' : '取消网盘上的这笔任务？';
  const detailText = '只向 ' + providerLabel + ' 申请取消「' + taskLabel + '」。' +
    (isIntermediate ? '如果已经交给网盘，网盘可能继续下载。' : '收到网盘确认后才会标记已取消。');
  const confirmLabel = isIntermediate ? '确认取消中间服务任务' : '确认取消网盘任务';

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4">
      <div
        aria-hidden="true"
        onClick={() => {
          if (!busy) onClose();
        }}
        className="fixed inset-0 bg-[var(--bg-root)] opacity-80"
      />

      <dialog
        ref={dialogRef}
        onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}
        onClick={(e) => {
          if (busy || e.target !== e.currentTarget) return;
          const rect = e.currentTarget.getBoundingClientRect();
          if (e.clientX < rect.left || e.clientX > rect.right ||
              e.clientY < rect.top || e.clientY > rect.bottom) onClose();
        }}
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        className="fixed z-10 m-auto max-h-[calc(100dvh-1.5rem)] w-[calc(100%-1.5rem)] max-w-md overflow-y-auto rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4 text-[var(--text-primary)] shadow-2xl space-y-4 sm:p-5"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-2.5 min-w-0">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--danger)]" />
            <div className="min-w-0 space-y-2">
              <h3 id={titleId} className="text-base font-semibold text-[var(--ink)] break-words">
                {heading}
              </h3>

              <p
                id={descId}
                className="text-xs text-[var(--text-dim)] leading-relaxed break-words"
              >
                {detailText} 不会删除文件，也不保证立即腾出空位。
              </p>
            </div>
          </div>

          <button
            type="button"
            disabled={busy}
            aria-label="关闭远端取消确认弹窗"
            onClick={onClose}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-[var(--text-dim)] disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex flex-col gap-2 sm:flex-row sm:justify-end">
          <button
            ref={cancelBtnRef}
            type="button"
            disabled={busy}
            onClick={onClose}
            className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-4 py-2 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
          >
            暂不操作
          </button>
          <button
            type="button"
            disabled={busy || !armed}
            onClick={onConfirm}
            className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg border px-4 py-2 text-xs font-semibold disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
            style={{
              color: 'var(--danger)',
              borderColor: 'var(--danger)',
              backgroundColor: 'color-mix(in srgb, var(--danger) 14%, transparent)',
            }}
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            <span>{busy ? '提交中' : confirmLabel}</span>
          </button>
        </div>
      </dialog>
    </div>
  );
}
