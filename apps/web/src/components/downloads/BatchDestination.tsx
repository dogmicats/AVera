import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronUp,
  Folder,
  Loader2,
  RefreshCw,
  RotateCcw,
} from 'lucide-react';
import { chooseBatchDestination } from '@/api/downloads';
import type { BatchChoice, BatchChoiceDuration } from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface BatchDestinationProps {
  choices: BatchChoice[];
  disabled?: boolean;
  onUpdated: (updated: BatchChoice) => void;
  onRefresh: () => void;
  onOpenChange?: (open: boolean) => void;
}

function getHttpStatus(err: unknown): number | null {
  if (typeof err === 'object' && err !== null && 'status' in err) {
    const status = (err as { status?: unknown }).status;
    return typeof status === 'number' ? status : null;
  }
  return null;
}

function cleanProviderName(raw?: string): string {
  return String(raw || '').replace(/\s*[（(]OpenList[)）]/gi, '').trim();
}

function formatSummaryTarget(item: BatchChoice): string {
  if (!item.selected) {
    return cleanProviderName(item.default_text) || '跟随默认路线';
  }
  const matched = item.options.find((opt) => opt.provider === item.selected);
  const name = cleanProviderName(matched?.name) || item.selected;
  const folder = matched?.folder?.trim();
  const scope = item.duration === 'always' ? '以后每批' : '仅下一批';
  return `${name}${folder ? ` → ${folder}` : ''}（${scope}）`;
}

export function BatchDestination({
  choices,
  disabled = false,
  onUpdated,
  onRefresh,
  onOpenChange,
}: BatchDestinationProps) {
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);

  const sessionKey = useMemo(() => {
    const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
    return `${accountKey}|${transportCfg.serverBase}`;
  }, [authUser, transportCfg]);

  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [draftProvider, setDraftProvider] = useState<string>('');
  const [draftDuration, setDraftDuration] = useState<BatchChoiceDuration>('next');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [errorState, setErrorState] = useState<{ id: string; message: string; stale: boolean } | null>(null);

  const mountedRef = useRef(true);
  const seqRef = useRef(0);
  const lockRef = useRef(false);
  const prevSessionRef = useRef(sessionKey);
  const bossRef = useRef(isBossMode);
  bossRef.current = isBossMode;
  const onOpenChangeRef = useRef(onOpenChange);
  onOpenChangeRef.current = onOpenChange;

  const clearDraft = useCallback(() => {
    seqRef.current += 1;
    setExpandedId(null);
    setDraftProvider('');
    setDraftDuration('next');
    setErrorState(null);
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    const onVisibility = () => {
      if (document.hidden) clearDraft();
    };
    const onPageHide = () => clearDraft();
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', onPageHide);
    return () => {
      mountedRef.current = false;
      seqRef.current += 1;
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', onPageHide);
    };
  }, [clearDraft]);

  useEffect(() => {
    if (prevSessionRef.current !== sessionKey) {
      prevSessionRef.current = sessionKey;
      clearDraft();
    }
    if (!authUser || isBossMode) {
      clearDraft();
    }
  }, [sessionKey, authUser, isBossMode, clearDraft]);

  useEffect(() => {
    if (expandedId && !choices.some((c) => c.id === expandedId)) {
      clearDraft();
    }
  }, [choices, expandedId, clearDraft]);

  useEffect(() => {
    onOpenChangeRef.current?.(expandedId !== null);
  }, [expandedId]);

  useEffect(() => {
    return () => {
      onOpenChangeRef.current?.(false);
    };
  }, []);

  useEffect(() => {
    if (!expandedId) return;
    const frame = requestAnimationFrame(() => {
      const panel = document.querySelector<HTMLElement>('[data-batch-open="true"]');
      if (panel && panel.getBoundingClientRect().bottom > window.innerHeight - 88) {
        panel.scrollIntoView({ block: 'start' });
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [expandedId]);

  const handleToggle = (item: BatchChoice) => {
    if (disabled || lockRef.current || isBossMode) return;
    if (expandedId === item.id) {
      clearDraft();
      return;
    }
    const existingAvailable = item.options.find(
      (opt) => opt.provider === item.selected && opt.available,
    );
    setExpandedId(item.id);
    setDraftProvider(existingAvailable ? existingAvailable.provider : '');
    setDraftDuration(item.selected ? item.duration : 'next');
    setErrorState(null);
  };

  const commitChoice = async (
    item: BatchChoice,
    provider: string,
    duration: BatchChoiceDuration,
  ) => {
    if (!authUser || isBossMode || disabled || lockRef.current) return;
    const isSameSession = captureSession();
    const seq = ++seqRef.current;

    lockRef.current = true;
    setBusyId(item.id);
    setErrorState(null);

    try {
      const updated = await chooseBatchDestination(item.id, item.revision, provider, duration);
      if (!mountedRef.current || seq !== seqRef.current) return;
      if (!isSameSession() || bossRef.current || document.hidden) {
        clearDraft();
        return;
      }
      onUpdated(updated);
      clearDraft();
      pushToast(
        provider
          ? duration === 'always'
            ? '已设定以后每批接收网盘'
            : '已设定下一批接收网盘'
          : '已恢复默认路线',
        'accent',
      );
      onRefresh();
    } catch (err) {
      if (!mountedRef.current || seq !== seqRef.current || !isSameSession()) return;
      const status = getHttpStatus(err);
      if (status === 403) {
        clearDraft();
        pushToast('当前账号暂不可调整该批次去向', 'info');
        onRefresh();
        return;
      }
      if (status === 409) {
        setErrorState({
          id: item.id,
          message: '批次状态已更新，请刷新列表后重新选择。',
          stale: true,
        });
        return;
      }
      setErrorState({
        id: item.id,
        message: '保存未完成，请刷新后重试。',
        stale: false,
      });
    } finally {
      lockRef.current = false;
      if (mountedRef.current) setBusyId(null);
    }
  };

  if (!authUser || isBossMode || choices.length === 0) return null;

  return (
    <section
      aria-label="下一批接收网盘"
      className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] divide-y divide-[var(--stroke)] overflow-hidden"
    >
      {choices.map((item) => {
        const isOpen = expandedId === item.id;
        const isBusy = busyId === item.id;
        const anyBusy = disabled || busyId !== null;
        const itemError = errorState?.id === item.id ? errorState : null;
        const selectedOption = item.options.find((opt) => opt.provider === draftProvider);
        const canConfirm = Boolean(
          draftProvider &&
            selectedOption?.available &&
            !anyBusy &&
            (item.blocked ||
              draftProvider !== item.selected ||
              draftDuration !== item.duration),
        );
        const canReset = Boolean((item.selected || item.blocked) && !anyBusy);
        const titleLabel =
          item.target_mark && !item.label.includes(item.target_mark)
            ? `${item.label} · ${item.target_mark}`
            : item.label;

        return (
          <div key={item.id} data-batch-open={isOpen || undefined} className="px-4 py-3 space-y-2.5 scroll-mt-20 scroll-mb-28">
            {/* Compact summary row */}
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0 space-y-0.5 text-xs">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-medium text-[var(--ink)] break-words">
                    {titleLabel || '自动批次'}
                  </span>
                  {item.blocked ? (
                    <span
                      className="rounded-full border px-2 py-0.5 text-[11px] font-medium"
                      style={{
                        color: 'var(--danger)',
                        borderColor: 'color-mix(in srgb, var(--danger) 42%, transparent)',
                        backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                      }}
                    >
                      待重新选择
                    </span>
                  ) : item.selected ? (
                    <span
                      className="rounded-full border px-2 py-0.5 text-[11px] font-medium"
                      style={{
                        color: 'var(--gold)',
                        borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                        backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                      }}
                    >
                      {item.duration === 'always' ? '已固定网盘' : '仅下一批'}
                    </span>
                  ) : null}
                </div>

                <p className="text-[var(--text-primary)] break-words">
                  {item.blocked
                    ? '原选网盘暂不可用，当前不会转交其他网盘，请重新选择或恢复默认。'
                    : `下一批去向：${formatSummaryTarget(item)}`}
                </p>

                {item.last && item.last.count > 0 && (
                  <p className="text-[11px] text-[var(--text-dim)] break-words">
                    上一批已排队 {item.last.count} 笔（{item.last.name}，不含已下载进度）
                  </p>
                )}
              </div>

              <button
                type="button"
                aria-expanded={isOpen}
                disabled={anyBusy}
                onClick={() => handleToggle(item)}
                className="inline-flex min-h-[34px] shrink-0 items-center justify-center gap-1.5 self-start rounded-xl border px-3 py-1.5 text-xs font-medium disabled:opacity-50 sm:self-center focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                style={
                  isOpen || item.blocked
                    ? {
                        color: 'var(--gold)',
                        borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                        backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                      }
                    : {
                        color: 'var(--text-primary)',
                        borderColor: 'var(--stroke)',
                        backgroundColor: 'var(--soft)',
                      }
                }
              >
                <span>{isOpen ? '收起' : '选网盘'}</span>
                {isOpen ? (
                  <ChevronUp className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
              </button>
            </div>

            {/* Expanded direct picker */}
            {isOpen && (
              <div className="space-y-3 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3 text-xs">
                {item.options.length === 0 ? (
                  <p className="text-[var(--text-dim)]">当前没有可选的接收网盘。</p>
                ) : (
                  <div className="space-y-1.5" role="radiogroup" aria-label="选择接收网盘">
                    {item.options.map((opt) => {
                      const checked = draftProvider === opt.provider;
                      const isCurrent = item.selected === opt.provider;
                      return (
                        <button
                          key={opt.provider}
                          type="button"
                          role="radio"
                          aria-checked={checked}
                          disabled={!opt.available || anyBusy}
                          onClick={() => {
                            setDraftProvider(opt.provider);
                            setErrorState(null);
                          }}
                          className="flex w-full items-start gap-2.5 rounded-xl border px-3 py-2 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-55"
                          style={
                            checked
                              ? {
                                  borderColor: 'var(--gold)',
                                  backgroundColor:
                                    'color-mix(in srgb, var(--gold) 12%, transparent)',
                                }
                              : {
                                  borderColor: 'var(--stroke)',
                                  backgroundColor: 'var(--card)',
                                }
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
                                : {
                                    borderColor: 'var(--stroke)',
                                    backgroundColor: 'var(--soft)',
                                  }
                            }
                          >
                            {checked && <Check className="h-3 w-3" />}
                          </span>

                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-medium text-[var(--ink)] break-words">
                                {opt.name || opt.provider}
                              </span>
                              {isCurrent && !item.blocked && (
                                <span className="rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-1.5 py-0.5 text-[10px] text-[var(--text-dim)]">
                                  当前选择
                                </span>
                              )}
                              {!opt.available && (
                                <span className="text-[11px] text-[var(--danger)]">暂不可选</span>
                              )}
                            </div>

                            <div className="flex items-center gap-1 text-[11px] text-[var(--text-dim)] min-w-0">
                              <Folder className="h-3 w-3 shrink-0" />
                              <span className="truncate">
                                {opt.folder.trim() || '未选文件夹'}
                              </span>
                            </div>

                            {opt.reason.trim() && (
                              <p
                                className="text-[11px] break-words"
                                style={{
                                  color: opt.available ? 'var(--gold)' : 'var(--danger)',
                                }}
                              >
                                {opt.reason.trim()}
                              </p>
                            )}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}

                {/* Duration toggle: default 'next' */}
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  <span className="text-[11px] text-[var(--text-dim)]">生效范围：</span>
                  {(
                    [
                      ['next', '仅下一批'],
                      ['always', '以后的每一批'],
                    ] as const
                  ).map(([val, text]) => {
                    const active = draftDuration === val;
                    return (
                      <button
                        key={val}
                        type="button"
                        aria-pressed={active}
                        disabled={anyBusy}
                        onClick={() => setDraftDuration(val)}
                        className="min-h-[30px] rounded-lg border px-2.5 py-1 text-[11px] font-medium disabled:opacity-50"
                        style={
                          active
                            ? {
                                color: 'var(--gold)',
                                borderColor: 'var(--gold)',
                                backgroundColor:
                                  'color-mix(in srgb, var(--gold) 12%, transparent)',
                              }
                            : {
                                color: 'var(--text-primary)',
                                borderColor: 'var(--stroke)',
                                backgroundColor: 'var(--card)',
                              }
                        }
                      >
                        {text}
                      </button>
                    );
                  })}
                </div>

                <p className="text-[11px] leading-relaxed text-[var(--text-dim)]">
                  只影响新任务。额度不足会等待，不换网盘。选「仅下一批」时，有新任务入队才算一批。
                </p>

                {itemError && (
                  <div
                    role="alert"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[11px]"
                    style={{
                      color: 'var(--danger)',
                      borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                      backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                    }}
                  >
                    <span className="inline-flex items-start gap-1.5 min-w-0">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span className="break-words">{itemError.message}</span>
                    </span>
                    {itemError.stale && (
                      <button
                        type="button"
                        disabled={anyBusy}
                        onClick={() => {
                          clearDraft();
                          onRefresh();
                        }}
                        className="inline-flex shrink-0 items-center gap-1 underline"
                      >
                        <RefreshCw className="h-3 w-3" />
                        <span>刷新列表</span>
                      </button>
                    )}
                  </div>
                )}

                <div className="flex flex-col-reverse gap-2 border-t border-[var(--stroke)] pt-2.5 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    {canReset && (
                      <button
                        type="button"
                        disabled={anyBusy}
                        onClick={() => void commitChoice(item, '', 'next')}
                        className="inline-flex min-h-[34px] w-full items-center justify-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-45 sm:w-auto"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        <span>恢复默认</span>
                      </button>
                    )}
                  </div>

                  <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center">
                    <button
                      type="button"
                      disabled={anyBusy}
                      onClick={clearDraft}
                      className="min-h-[34px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3.5 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-45"
                    >
                      取消
                    </button>
                    <button
                      type="button"
                      disabled={!canConfirm}
                      onClick={() => void commitChoice(item, draftProvider, draftDuration)}
                      className="inline-flex min-h-[34px] items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-4 py-1.5 text-xs font-semibold text-[var(--bg-root)] disabled:cursor-not-allowed disabled:opacity-45"
                    >
                      {isBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      <span>{isBusy ? '确认中…' : '确认选定'}</span>
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        );
      })}
    </section>
  );
}
