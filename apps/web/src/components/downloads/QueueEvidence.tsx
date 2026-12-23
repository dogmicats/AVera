import { useEffect, useId, useRef, useState } from 'react';
import { AlertTriangle, Info, Loader2, X } from 'lucide-react';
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
  return `${date.getMonth() + 1}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function getRemoteCancelButtonLabel(_scope: RemoteCancelCapability['scope']): string {
  return '取消任务';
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
    <div role="region" aria-label="下载通道提醒" className="space-y-2">
      {alerts.map((alert) => {
        const serviceName = resolveProviderName(alert.provider);
        const capacityText =
          Number.isFinite(alert.capacity) && alert.capacity > 0
            ? `${alert.occupied}/${alert.capacity}`
            : `${alert.occupied}`;
        const isSelected = activeQueueKey === alert.key;

        return (
          <div
            key={alert.key}
            className="flex flex-col gap-2 rounded-xl border px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
            style={{
              borderColor: isSelected
                ? 'var(--gold)'
                : 'color-mix(in srgb, var(--gold) 42%, transparent)',
              backgroundColor: 'color-mix(in srgb, var(--gold) 9%, transparent)',
              color: 'var(--text-primary)',
            }}
          >
            <div className="flex items-center gap-2 min-w-0">
              <AlertTriangle className="h-4 w-4 shrink-0 text-[var(--gold)]" />
              <p className="min-w-0 leading-relaxed break-words">
                <strong className="text-[var(--ink)]">{serviceName} 通道已满（{capacityText}）</strong>
                <span className="mx-1.5 text-[var(--text-dim)]">·</span>
                <span>{alert.stalled} 个长时间卡在 0%，{alert.waiting} 个正在等空位</span>
                {isSelected && <span className="ml-1.5 text-[var(--text-dim)]">（当前筛选 {filteredTotal} 项）</span>}
              </p>
            </div>

            <button
              type="button"
              disabled={disabled}
              onClick={() => (isSelected ? onClearQueue() : onSelectQueue(alert.key))}
              className="inline-flex min-h-[32px] shrink-0 items-center justify-center rounded-lg border px-3 py-1 text-xs font-medium disabled:opacity-50"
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
              {isSelected ? '查看全部' : '只看受影响任务'}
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
  const cancelNote =
    cancelStatus === 'pending'
      ? '正在取消云端任务…'
      : cancelStatus === 'unknown'
        ? '取消结果待确认，点「重新检查」刷新'
        : cancelStatus === 'confirmed'
          ? '云端任务已取消'
          : '';

  const statusPill =
    observation?.status === 'stalled'
      ? '长时间卡在 0%'
      : observation?.queue_role === 'waiting'
        ? '排队等空位'
        : '';

  const observationNote =
    hasServerReason || !observation
      ? ''
      : observation.status === 'stalled'
        ? '一直没有速度，可直接取消让后面的先下'
        : '';

  if (!cancelNote && !statusPill && !observationNote) return null;

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      {cancelNote && (
        <span className="inline-flex items-center gap-1 text-[var(--gold)]">
          <Info className="h-3.5 w-3.5 shrink-0" />
          <span>{cancelNote}</span>
        </span>
      )}
      {statusPill && (
        <span
          className="inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium"
          style={
            observation?.status === 'stalled'
              ? {
                  borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                  backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                  color: 'var(--gold)',
                }
              : {
                  borderColor: 'var(--stroke)',
                  backgroundColor: 'var(--soft)',
                  color: 'var(--text-dim)',
                }
          }
        >
          {statusPill}
        </span>
      )}
      {observationNote && <span className="text-[var(--text-dim)]">{observationNote}</span>}
    </div>
  );
}

export function RemoteCancelDialog({
  scope: _scope,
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
    const arm = window.setTimeout(() => setArmed(true), 250);
    return () => {
      window.clearTimeout(arm);
      dlg?.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);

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
        onCancel={(e) => {
          e.preventDefault();
          if (!busy) onClose();
        }}
        onClick={(e) => {
          if (busy || e.target !== e.currentTarget) return;
          const rect = e.currentTarget.getBoundingClientRect();
          if (
            e.clientX < rect.left ||
            e.clientX > rect.right ||
            e.clientY < rect.top ||
            e.clientY > rect.bottom
          ) {
            onClose();
          }
        }}
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        className="fixed z-10 m-auto max-h-[calc(100dvh-1.5rem)] w-[calc(100%-1.5rem)] max-w-md overflow-y-auto rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4 text-[var(--text-primary)] shadow-2xl space-y-4 sm:p-5"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-2.5 min-w-0">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--danger)]" />
            <div className="min-w-0 space-y-1.5">
              <h3 id={titleId} className="text-base font-semibold text-[var(--ink)] break-words">
                取消这项下载？
              </h3>
              <p id={descId} className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                将通知 {providerLabel} 取消「{taskLabel}」，腾出通道给后面的任务。已下载好的文件不会被删除。
              </p>
            </div>
          </div>

          <button
            type="button"
            disabled={busy}
            aria-label="关闭弹窗"
            onClick={onClose}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-[var(--text-dim)] disabled:opacity-50"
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
            className="inline-flex min-h-[40px] items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-4 py-2 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50"
          >
            算了
          </button>
          <button
            type="button"
            disabled={busy || !armed}
            onClick={onConfirm}
            className="inline-flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg border px-4 py-2 text-xs font-semibold disabled:opacity-50"
            style={{
              color: 'var(--danger)',
              borderColor: 'var(--danger)',
              backgroundColor: 'color-mix(in srgb, var(--danger) 14%, transparent)',
            }}
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            <span>{busy ? '取消中…' : '确认取消'}</span>
          </button>
        </div>
      </dialog>
    </div>
  );
}
