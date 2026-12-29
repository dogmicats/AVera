import { formatCopyPace, formatCopyEta } from '../LocalCopies';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Cloud,
  HardDrive,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Settings,
  X,
} from 'lucide-react';
import type { TransferAction, TransferRow, TransferSnapshot } from '@/api/downloads';

export interface TransferPanelProps {
  anchor: HTMLButtonElement;
  data: TransferSnapshot | null;
  loading: boolean;
  error: string;
  busy: string;
  notice: string;
  onClose: () => void;
  onRefresh: () => void;
  onOpen: (section: 'cloud' | 'local' | 'settings') => void;
  onAction: (row: TransferRow, action: TransferAction) => void;
}

type QuickAction = 'pause' | 'resume' | 'retry' | 'check';

const QUICK_ACTIONS: QuickAction[] = ['pause', 'resume', 'retry', 'check'];
const ACTION_LABEL: Record<QuickAction, { label: string; title: string; accent: boolean }> = {
  pause: { label: '暂停', title: '暂停此任务', accent: false },
  resume: { label: '继续', title: '继续此任务', accent: true },
  retry: { label: '重试', title: '继续或重试此任务', accent: true },
  check: { label: '核对', title: '仅核对状态，不重发', accent: false },
};

const EDGE = 8;
const MOBILE_MAX = 520;
const DESKTOP_WIDTH = 388;

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value >= 100 || i === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[i]}`;
}

function formatPercent(row: TransferRow): number | null {
  if (typeof row.progress !== 'number' || !Number.isFinite(row.progress)) return null;
  const clamped = Math.max(0, Math.min(100, row.progress));
  if (clamped >= 100 && Number.isFinite(row.bytes_total) && row.bytes_total > 0 && row.bytes_done < row.bytes_total) {
    return 99;
  }
  return Math.floor(clamped * 10) / 10;
}

function isFailureRow(row: TransferRow): boolean {
  return row.problem === true;
}

function tint(token: '--gold' | '--danger', bg = 12, border = 38): CSSProperties {
  return {
    color: `var(${token})`,
    borderColor: `color-mix(in srgb, var(${token}) ${border}%, transparent)`,
    backgroundColor: `color-mix(in srgb, var(${token}) ${bg}%, transparent)`,
  };
}

function renderActionIcon(action: QuickAction, spinning: boolean) {
  if (spinning) return <Loader2 className="h-3 w-3 animate-spin" />;
  if (action === 'pause') return <Pause className="h-3 w-3" />;
  if (action === 'resume') return <Play className="h-3 w-3" />;
  if (action === 'retry') return <RotateCcw className="h-3 w-3" />;
  return <RefreshCw className="h-3 w-3" />;
}

// Always set all four edges explicitly so resizing between desktop and mobile never leaks UA inset values.
function computeDialogStyle(anchor: HTMLButtonElement): CSSProperties {
  const vw = window.innerWidth;
  const vh = window.innerHeight;

  if (vw < MOBILE_MAX) {
    return {
      position: 'fixed',
      margin: 0,
      padding: 0,
      top: 'auto',
      right: 'auto',
      bottom: `calc(${EDGE}px + env(safe-area-inset-bottom, 0px))`,
      left: `${EDGE}px`,
      width: `${Math.max(240, vw - EDGE * 2)}px`,
      maxWidth: 'none',
      maxHeight: `${Math.max(240, Math.min(Math.floor(vh * 0.78), vh - EDGE * 2 - 36))}px`,
    };
  }

  const rect = anchor.getBoundingClientRect();
  const width = Math.min(DESKTOP_WIDTH, vw - EDGE * 2);
  const left = Math.max(EDGE, Math.min(rect.right - width, vw - width - EDGE));
  const top = Math.max(EDGE, Math.min(rect.bottom + 8, vh - 240));
  const maxHeight = Math.max(240, Math.min(540, vh - top - EDGE));

  return {
    position: 'fixed',
    margin: 0,
    padding: 0,
    top: `${top}px`,
    right: 'auto',
    bottom: 'auto',
    left: `${left}px`,
    width: `${width}px`,
    maxWidth: 'none',
    maxHeight: `${maxHeight}px`,
  };
}

export function TransferPanel({
  anchor,
  data,
  loading,
  error,
  busy,
  notice,
  onClose,
  onRefresh,
  onOpen,
  onAction,
}: TransferPanelProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  const backdropDownRef = useRef(false);
  onCloseRef.current = onClose;

  const [dialogStyle, setDialogStyle] = useState<CSSProperties>(() => computeDialogStyle(anchor));
  const updatePosition = useCallback(() => setDialogStyle(computeDialogStyle(anchor)), [anchor]);

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const prevActive = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const prevHtmlOverflow = document.documentElement.style.overflow;
    const prevBodyOverflow = document.body.style.overflow;
    document.documentElement.style.overflow = 'hidden';
    document.body.style.overflow = 'hidden';

    if (typeof dialog.showModal === 'function' && !dialog.open) dialog.showModal();
    panelRef.current?.focus({ preventScroll: true });

    // Keep app-level privacy shortcut (F9) reachable while dialog is open.
    return () => {
      if (dialog.open && typeof dialog.close === 'function') dialog.close();
      document.documentElement.style.overflow = prevHtmlOverflow;
      document.body.style.overflow = prevBodyOverflow;
      if (anchor.isConnected) anchor.focus({ preventScroll: true });
      else if (prevActive?.isConnected) prevActive.focus({ preventScroll: true });
    };
  }, [anchor]);

  useEffect(() => {
    updatePosition();
    window.addEventListener('resize', updatePosition, { passive: true });
    window.addEventListener('scroll', updatePosition, { passive: true });
    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition);
    };
  }, [updatePosition]);

  const items = useMemo(() => (data && Array.isArray(data.items) ? data.items : []), [data]);
  const activeCount = data ? Math.max(0, data.active) : 0;
  const attentionCount = data ? Math.max(0, data.attention) : 0;
  const shownActive = useMemo(() => items.filter((r) => r.bucket === 'active').length, [items]);
  const shownAttention = useMemo(() => items.filter((r) => r.bucket === 'attention').length, [items]);
  const hasMore = activeCount > shownActive || attentionCount > shownAttention;
  const hasFailed = useMemo(() => items.some(isFailureRow), [items]);
  const needsSetup = Boolean(data?.setup || items.some((r) => r.needs_setup));
  const cleanError = error.trim();
  const cleanNotice = notice.trim();
  const actionsDisabled = busy.trim().length > 0 || Boolean(cleanError);

  if (typeof document === 'undefined') return null;

  return createPortal(
    <dialog
      ref={dialogRef}
      data-transfer-panel=""
      aria-labelledby="transfer-panel-title"
      style={dialogStyle}
      onCancel={(e) => {
        e.preventDefault();
        onCloseRef.current();
      }}
      onPointerDown={(e) => {
        backdropDownRef.current = e.target === dialogRef.current;
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current && backdropDownRef.current) onCloseRef.current();
        backdropDownRef.current = false;
      }}
      className="overflow-hidden rounded-2xl border border-[var(--stroke)] bg-[var(--card)] text-[var(--text-primary)] shadow-2xl backdrop:bg-[var(--bg-root)] backdrop:opacity-45"
    >
      <div ref={panelRef} tabIndex={-1} className="flex max-h-[inherit] flex-col outline-none">
        {/* Header */}
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--stroke)] px-3.5 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <h2 id="transfer-panel-title" className="shrink-0 text-sm font-semibold text-[var(--ink)]">
              下载进度
            </h2>
            {data && (
              <div className="flex items-center gap-1.5 text-[11px] tabular-nums">
                <span className={activeCount > 0 ? 'font-medium text-[var(--gold)]' : 'text-[var(--text-dim)]'}>
                  进行中 {activeCount}
                </span>
                {attentionCount > 0 && (
                  <span className={`font-medium ${hasFailed ? 'text-[var(--danger)]' : 'text-[var(--gold)]'}`}>
                    · 待处理 {attentionCount}
                  </span>
                )}
              </div>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              aria-label="刷新"
              aria-busy={loading}
              aria-disabled={loading}
              title="刷新"
              onClick={() => { if (!loading) onRefresh(); }}
              className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-[var(--text-dim)] hover:bg-[var(--soft)] hover:text-[var(--ink)] aria-disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              aria-label="关闭"
              title="关闭"
              onClick={() => onCloseRef.current()}
              className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-[var(--text-dim)] hover:bg-[var(--soft)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Single compact top notice zone */}
        {(needsSetup || cleanNotice || (cleanError && data)) && (
          <div className="shrink-0 divide-y divide-[var(--stroke)] border-b border-[var(--stroke)] bg-[var(--soft)] text-xs">
            {needsSetup && (
              <div className="flex items-center justify-between gap-2 px-3.5 py-2">
                <span className="min-w-0 truncate text-[var(--gold)]">需先连接下载服务或选目录</span>
                <button
                  type="button"
                  onClick={() => onOpen('settings')}
                  className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] font-medium focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
                  style={tint('--gold', 14, 42)}
                >
                  <Settings className="h-3 w-3" />
                  <span>去连接</span>
                </button>
              </div>
            )}

            {cleanNotice && (
              <div role="status" aria-live="polite" className="px-3.5 py-1.5 text-[11px] text-[var(--text-primary)] break-words">
                {cleanNotice}
              </div>
            )}

            {cleanError && data && (
              <div role="alert" className="flex items-center justify-between gap-2 px-3.5 py-1.5 text-[11px] text-[var(--danger)]">
                <span className="min-w-0 break-words">{cleanError}</span>
                <button
                  type="button"
                  aria-disabled={loading}
                  onClick={() => { if (!loading) onRefresh(); }}
                  className="shrink-0 whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] font-medium"
                  style={tint('--danger', 10, 42)}
                >
                  重试
                </button>
              </div>
            )}
          </div>
        )}

        {/* Scrollable task list */}
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
          {!data && loading ? (
            <div className="flex items-center justify-center gap-2 py-10 text-xs text-[var(--text-dim)]">
              <Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" />
              <span>加载中…</span>
            </div>
          ) : !data && cleanError ? (
            <div className="space-y-2.5 px-4 py-8 text-center">
              <AlertTriangle className="mx-auto h-5 w-5 text-[var(--danger)]" />
              <p className="text-xs text-[var(--text-primary)] break-words">{cleanError}</p>
              <button
                type="button"
                onClick={() => { if (!loading) onRefresh(); }}
                className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3.5 py-1 text-xs font-semibold text-[var(--bg-root)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                <span>重试</span>
              </button>
            </div>
          ) : !data ? (
            <div className="px-4 py-8 text-center text-xs text-[var(--text-dim)]">暂无数据，请重试</div>
          ) : items.length === 0 ? (
            <div className="space-y-1 px-4 py-8 text-center">
              <p className="text-xs font-medium text-[var(--ink)]">
                {activeCount > 0 || attentionCount > 0
                  ? `进行中 ${activeCount} 项${attentionCount > 0 ? `，待处理 ${attentionCount} 项` : ''}`
                  : '暂无进行中或待处理任务'}
              </p>
              {(activeCount > 0 || attentionCount > 0) && (
                <p className="text-[11px] text-[var(--text-dim)]">可点下方进入完整页查看</p>
              )}
            </div>
          ) : (
            <div className="divide-y divide-[var(--stroke)]">
              {items.map((row) => {
                const rowKey = `${row.kind}:${row.id}`;
                const isRowBusy = busy === rowKey;
                const pct = formatPercent(row);
                const failed = isFailureRow(row);
                const hasTotal = Number.isFinite(row.bytes_total) && row.bytes_total > 0;
                const hasDone = Number.isFinite(row.bytes_done) && row.bytes_done > 0;
                const rateText = [formatCopyPace(row), formatCopyEta(row.eta_seconds)].filter(Boolean).join(' · ');
                const quickActions = QUICK_ACTIONS.filter((a) => row.actions.includes(a));
                const statusLabel =
                  row.status.trim() ||
                  (row.bucket === 'done'
                    ? row.kind === 'cloud'
                      ? '云端已完成'
                      : '本地已完成'
                    : failed
                      ? '失败'
                      : row.bucket === 'attention'
                        ? '等待处理'
                        : '进行中');
                const detailText = row.detail.trim();
                const showBar = pct !== null && row.bucket !== 'done';

                const isCalmQueueRow =
                  !failed &&
                  row.bucket === 'active' &&
                  /(?:排队|等额度|等配额)/.test(statusLabel);

                return (
                  <article key={rowKey} className="space-y-1.5 px-3.5 py-2.5">
                    {/* Line 1: title + restrained inline action(s) */}
                    <div className="flex items-start justify-between gap-2">
                      <h3
                        title={row.title.trim() || undefined}
                        className="min-w-0 flex-1 line-clamp-2 text-[13px] font-medium leading-snug text-[var(--ink)] break-words"
                      >
                        {row.title.trim() || '未命名任务'}
                      </h3>

                      {quickActions.length > 0 && (
                        <div className="flex shrink-0 items-center gap-1">
                          {quickActions.map((action) => {
                            const meta = ACTION_LABEL[action];
                            return (
                              <button
                                key={action}
                                type="button"
                                title={meta.title}
                                disabled={actionsDisabled}
                                onClick={() => onAction(row, action)}
                                className="inline-flex min-h-[26px] items-center gap-1 whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] font-medium transition-opacity disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
                                style={
                                  meta.accent
                                    ? tint('--gold')
                                    : {
                                        color: 'var(--text-primary)',
                                        borderColor: 'var(--stroke)',
                                        backgroundColor: 'var(--soft)',
                                      }
                                }
                              >
                                {renderActionIcon(action, isRowBusy)}
                                <span>{meta.label}</span>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>

                    {/* Line 2: kind · status + progress numbers */}
                    <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 text-[11px] leading-tight">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span className="inline-flex shrink-0 items-center gap-1 text-[var(--text-dim)]">
                          {row.kind === 'cloud' ? <Cloud className="h-3 w-3" /> : <HardDrive className="h-3 w-3" />}
                          <span>{row.kind === 'cloud' ? '云端' : '本地'}</span>
                        </span>
                        <span className="text-[var(--stroke)]">·</span>
                        <span
                          className="inline-flex min-w-0 items-center gap-1 truncate font-medium"
                          style={{
                            color: failed
                              ? 'var(--danger)'
                              : row.bucket === 'done' || isCalmQueueRow
                                ? 'var(--text-dim)'
                                : 'var(--gold)',
                          }}
                        >
                          {failed ? (
                            <AlertTriangle className="h-3 w-3 shrink-0" />
                          ) : row.bucket === 'attention' || isCalmQueueRow ? (
                            <Clock className="h-3 w-3 shrink-0" />
                          ) : row.bucket === 'done' && row.kind === 'local' ? (
                            <CheckCircle2 className="h-3 w-3 shrink-0 text-[var(--gold)]" />
                          ) : null}
                          <span className="truncate">{statusLabel}</span>
                        </span>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5 tabular-nums text-[var(--text-dim)]">
                        {rateText && <span className="text-[var(--text-primary)]">{rateText}</span>}
                        {hasTotal ? (
                          <span>
                            {formatBytes(Math.max(0, row.bytes_done))} / {formatBytes(row.bytes_total)}
                          </span>
                        ) : hasDone ? (
                          <span>已传 {formatBytes(row.bytes_done)}</span>
                        ) : row.bucket === 'active' && pct === null && !isCalmQueueRow ? (
                          <span>未报进度</span>
                        ) : null}
                        {pct !== null && row.bucket !== 'done' && (
                          <span className="font-semibold text-[var(--ink)]">{pct}%</span>
                        )}
                      </div>
                    </div>

                    {/* Clear progress bar */}
                    {showBar && (
                      <div
                        className="h-1.5 w-full overflow-hidden rounded-full"
                        style={{ backgroundColor: 'color-mix(in srgb, var(--stroke) 75%, var(--soft))' }}
                      >
                        <div
                          className="h-full rounded-full transition-[width] duration-300"
                          style={{
                            width: `${pct}%`,
                            backgroundColor: failed ? 'var(--danger)' : 'var(--gold)',
                          }}
                        />
                      </div>
                    )}

                    {/* Important row detail kept visible */}
                    {detailText && (
                      <p
                        className={`text-[11px] leading-snug break-words ${failed ? 'text-[var(--text-primary)]' : 'text-[var(--text-dim)]'}`}
                      >
                        {detailText}
                      </p>
                    )}
                  </article>
                );
              })}

              {hasMore && (
                <p className="px-3.5 py-2 text-center text-[11px] text-[var(--text-dim)]">
                  其余任务请进完整页查看
                </p>
              )}
            </div>
          )}
        </div>

        {/* Compact non-wrapping footer */}
        <div className="flex shrink-0 items-center gap-2 border-t border-[var(--stroke)] bg-[var(--soft)] px-3 py-2">
          <button
            type="button"
            onClick={() => onOpen('cloud')}
            className="inline-flex min-h-[34px] flex-1 items-center justify-center gap-1 whitespace-nowrap rounded-xl border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
          >
            <Cloud className="h-3.5 w-3.5 shrink-0 text-[var(--gold)]" />
            <span>下载中心</span>
            <ArrowRight className="h-3 w-3 shrink-0 text-[var(--text-dim)]" />
          </button>

          {data?.can_local && (
            <button
              type="button"
              onClick={() => onOpen('local')}
              className="inline-flex min-h-[34px] flex-1 items-center justify-center gap-1 whitespace-nowrap rounded-xl border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
            >
              <HardDrive className="h-3.5 w-3.5 shrink-0 text-[var(--gold)]" />
              <span>本地保存</span>
              <ArrowRight className="h-3 w-3 shrink-0 text-[var(--text-dim)]" />
            </button>
          )}
        </div>
      </div>
    </dialog>,
    document.body,
  );
}
