import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  AlertTriangle,
  Check,
  ChevronLeft,
  ChevronRight,
  Folder,
  Loader2,
  RefreshCw,
  X,
} from 'lucide-react';
import { listDownloadFolders } from '@/api/downloads';
import type { Destination } from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface TaskFolderPickerProps {
  open: boolean;
  providerId: string;
  providerName?: string;
  title?: string;
  subtitle?: string;
  confirmLabel?: string;
  confirmNotice?: string;
  requireConfirm?: boolean;
  busy?: boolean;
  onSelect: (folder: Destination) => Promise<boolean | void> | void;
  onClose: () => void;
}

function isConcreteFolder(folder: Destination | null): folder is Destination {
  if (!folder) return false;
  const id = folder.id.trim();
  return Boolean(id) && id !== '0' && id !== '/';
}

export function TaskFolderPicker({
  open,
  providerId,
  providerName = '',
  title = '只为这次选文件夹',
  subtitle = '仅用于本次任务，不会改动默认保存目录。',
  confirmLabel = '使用此文件夹',
  confirmNotice = '仅安排这一笔任务，不会修改默认保存目录；确认后仍受额度、空间与暂停等原条件限制。',
  requireConfirm = false,
  busy = false,
  onSelect,
  onClose,
}: TaskFolderPickerProps) {
  const { authUser, transportCfg, captureSession, bossMode } = useApp();
  const isBossMode = Boolean(bossMode);

  const sessionKey = useMemo(() => {
    const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
    return `${accountKey}|${transportCfg.serverBase}`;
  }, [authUser, transportCfg]);

  const [stack, setStack] = useState<Destination[]>([]);
  const [items, setItems] = useState<Destination[]>([]);
  const [selectedFolder, setSelectedFolder] = useState<Destination | null>(null);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const seqRef = useRef(0);
  const lockRef = useRef(false);
  const prevSessionRef = useRef(sessionKey);
  const bossRef = useRef(isBossMode);
  bossRef.current = isBossMode;
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const resetLocalState = useCallback(() => {
    seqRef.current += 1;
    lockRef.current = false;
    setStack([]);
    setItems([]);
    setSelectedFolder(null);
    setLoading(false);
    setSubmitting(false);
    setConfirming(false);
    setError(null);
  }, []);

  const loadLevel = useCallback(
    async (targetProvider: string, parentId: string, nextStack: Destination[]) => {
      if (!authUser || bossRef.current || document.hidden || !targetProvider.trim()) return;
      const isSameSession = captureSession();
      const seq = ++seqRef.current;

      setLoading(true);
      setError(null);
      setConfirming(false);
      setStack(nextStack);
      setSelectedFolder(null);

      try {
        const res = await listDownloadFolders(targetProvider, parentId || '0');
        if (!mountedRef.current || seq !== seqRef.current) return;
        if (!isSameSession() || bossRef.current || document.hidden) {
          resetLocalState();
          onCloseRef.current();
          return;
        }
        const safeItems = Array.isArray(res?.items)
          ? res.items.filter((f) => isConcreteFolder(f) && Boolean(f.name.trim()))
          : [];
        setItems(safeItems);
        setLoading(false);
      } catch {
        if (!mountedRef.current || seq !== seqRef.current || !isSameSession()) return;
        setItems([]);
        setLoading(false);
        setError('读取目录失败，请确认该服务已连接后重试。');
      }
    },
    [authUser, captureSession, resetLocalState],
  );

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
      resetLocalState();
      if (open) onCloseRef.current();
    }
  }, [sessionKey, open, resetLocalState]);

  useEffect(() => {
    if (isBossMode) {
      resetLocalState();
      if (open) onCloseRef.current();
    }
  }, [isBossMode, open, resetLocalState]);

  useEffect(() => {
    if (!open) {
      resetLocalState();
      return;
    }
    if (!authUser || isBossMode || !providerId.trim()) {
      resetLocalState();
      return;
    }
    void loadLevel(providerId, '0', []);
  }, [open, authUser, isBossMode, providerId, loadLevel, resetLocalState]);

  useEffect(() => {
    if (!open) return;
    const closeOnHide = () => {
      if (document.hidden) {
        resetLocalState();
        onCloseRef.current();
      }
    };
    const closeOnPageHide = () => {
      resetLocalState();
      onCloseRef.current();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || lockRef.current) return;
      event.stopPropagation();
      if (confirming) {
        setConfirming(false);
      } else {
        onCloseRef.current();
      }
    };
    document.addEventListener('visibilitychange', closeOnHide);
    window.addEventListener('pagehide', closeOnPageHide);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('visibilitychange', closeOnHide);
      window.removeEventListener('pagehide', closeOnPageHide);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [open, confirming, resetLocalState]);

  const handleClose = () => {
    if (submitting || busy || lockRef.current) return;
    resetLocalState();
    onClose();
  };

  const handleCommit = async () => {
    if (!isConcreteFolder(selectedFolder) || loading || submitting || busy || lockRef.current) {
      return;
    }
    if (requireConfirm && !confirming) {
      setConfirming(true);
      return;
    }
    const isSameSession = captureSession();
    const seq = ++seqRef.current;
    lockRef.current = true;
    setSubmitting(true);
    setError(null);
    try {
      const result = await onSelect(selectedFolder);
      if (!mountedRef.current || seq !== seqRef.current) return;
      if (!isSameSession() || bossRef.current || document.hidden) {
        resetLocalState();
        onCloseRef.current();
        return;
      }
      if (result === false) {
        setSubmitting(false);
        setConfirming(false);
        setError('未能确认所选文件夹，请刷新后重试。');
        return;
      }
      resetLocalState();
      onCloseRef.current();
    } catch {
      if (!mountedRef.current || seq !== seqRef.current || !isSameSession()) return;
      setSubmitting(false);
      setConfirming(false);
      setError('未能确认所选文件夹，请刷新后重试。');
    } finally {
      lockRef.current = false;
    }
  };

  if (!open || !authUser || isBossMode || !providerId.trim()) return null;

  const currentParent = stack.length > 0 ? stack[stack.length - 1] : null;
  const isBusy = loading || submitting || busy;
  const canSubmit = isConcreteFolder(selectedFolder) && !isBusy && !error;

  const dialogNode = (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-2.5 sm:p-4">
      <div
        aria-hidden="true"
        onClick={handleClose}
        className="fixed inset-0 bg-[var(--bg-root)] opacity-80"
      />

      <dialog
        open
        aria-modal="true"
        aria-labelledby="task-folder-picker-title"
        className="relative z-10 m-0 flex max-h-[85vh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-0 text-[var(--text-primary)] shadow-2xl"
      >
        <div className="flex items-start justify-between gap-2.5 border-b border-[var(--stroke)] px-4 py-3">
          <div className="min-w-0">
            <h3
              id="task-folder-picker-title"
              className="text-sm font-semibold text-[var(--ink)] break-words"
            >
              {title}
              {providerName ? ` · ${providerName}` : ''}
            </h3>
            {subtitle && (
              <p className="mt-0.5 text-xs text-[var(--text-dim)] break-words">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            disabled={submitting || busy}
            aria-label="关闭文件夹选择"
            onClick={handleClose}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-[var(--text-dim)] disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Navigation bar */}
        <div className="border-b border-[var(--stroke)] bg-[var(--soft)] px-4 py-2.5 space-y-2">
          <div className="flex flex-wrap items-center gap-1 text-xs">
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void loadLevel(providerId, '0', [])}
              className="rounded px-1.5 py-0.5 font-medium text-[var(--text-primary)] hover:underline disabled:opacity-50"
            >
              全部目录
            </button>
            {stack.map((crumb, idx) => (
              <span key={crumb.id} className="inline-flex items-center gap-1 min-w-0">
                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--text-dim)]" />
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => {
                    const nextStack = stack.slice(0, idx + 1);
                    void loadLevel(providerId, crumb.id, nextStack);
                  }}
                  className="max-w-[130px] truncate rounded px-1.5 py-0.5 font-medium text-[var(--text-primary)] hover:underline disabled:opacity-50"
                >
                  {crumb.name}
                </button>
              </span>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {stack.length > 0 && (
              <button
                type="button"
                disabled={isBusy}
                onClick={() => {
                  const nextStack = stack.slice(0, -1);
                  const parentId = nextStack.length > 0 ? nextStack[nextStack.length - 1].id : '0';
                  void loadLevel(providerId, parentId, nextStack);
                }}
                className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                <span>上一级</span>
              </button>
            )}

            <button
              type="button"
              disabled={isBusy}
              onClick={() => void loadLevel(providerId, currentParent ? currentParent.id : '0', stack)}
              className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
              <span>{error ? '重试' : '刷新'}</span>
            </button>

            {currentParent && isConcreteFolder(currentParent) && (
              <button
                type="button"
                disabled={submitting || busy}
                onClick={() => {
                  setConfirming(false);
                  setSelectedFolder(currentParent);
                }}
                className="inline-flex min-h-[32px] max-w-full items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium disabled:opacity-50"
                style={
                  selectedFolder?.id === currentParent.id
                    ? {
                        color: 'var(--gold)',
                        borderColor: 'var(--gold)',
                        backgroundColor: 'color-mix(in srgb, var(--gold) 14%, transparent)',
                      }
                    : {
                        color: 'var(--text-primary)',
                        borderColor: 'var(--stroke)',
                        backgroundColor: 'var(--card)',
                      }
                }
              >
                <Check className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">选择当前：{currentParent.name}</span>
              </button>
            )}
          </div>
        </div>

        {/* Folder list */}
        <div className="flex-1 overflow-y-auto px-4 py-3">
          {error && (
            <div
              role="alert"
              className="mb-3 flex items-start justify-between gap-2 rounded-lg border px-3 py-2 text-xs"
              style={{
                color: 'var(--danger)',
                borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
              }}
            >
              <div className="flex items-start gap-2 min-w-0">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                <span className="break-words">{error}</span>
              </div>
              <button
                type="button"
                disabled={isBusy}
                onClick={() =>
                  void loadLevel(providerId, currentParent ? currentParent.id : '0', stack)
                }
                className="shrink-0 underline"
              >
                重试
              </button>
            </div>
          )}

          {loading ? (
            <div className="flex items-center justify-center gap-2 py-10 text-xs text-[var(--text-dim)]">
              <Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" />
              <span>正在读取目录…</span>
            </div>
          ) : error ? null : items.length === 0 ? (
            <div className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-8 text-center text-xs text-[var(--text-dim)]">
              <p>当前层级下没有子文件夹。</p>
              {currentParent && (
                <p className="mt-1">可点选上方「选择当前：{currentParent.name}」。</p>
              )}
            </div>
          ) : (
            <ul className="space-y-1.5">
              {items.map((folder) => {
                const isSelected = selectedFolder?.id === folder.id;
                return (
                  <li
                    key={folder.id}
                    className="flex items-center gap-2 rounded-xl border px-2.5 py-2 transition-colors"
                    style={
                      isSelected
                        ? {
                            borderColor: 'var(--gold)',
                            backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                          }
                        : {
                            borderColor: 'var(--stroke)',
                            backgroundColor: 'var(--soft)',
                          }
                    }
                  >
                    <button
                      type="button"
                      disabled={submitting || busy}
                      onClick={() => {
                        setConfirming(false);
                        setSelectedFolder(folder);
                      }}
                      className="flex min-w-0 flex-1 items-center gap-2.5 text-left disabled:opacity-50"
                    >
                      <span
                        className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full border"
                        style={
                          isSelected
                            ? {
                                borderColor: 'var(--gold)',
                                backgroundColor: 'var(--gold)',
                                color: 'var(--bg-root)',
                              }
                            : {
                                borderColor: 'var(--stroke)',
                                backgroundColor: 'var(--card)',
                              }
                        }
                      >
                        {isSelected && <Check className="h-3 w-3" />}
                      </span>
                      <Folder className="h-4 w-4 shrink-0 text-[var(--gold)]" />
                      <span className="truncate text-sm text-[var(--text-primary)]">
                        {folder.name}
                      </span>
                    </button>

                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => void loadLevel(providerId, folder.id, [...stack, folder])}
                      className="inline-flex min-h-[32px] shrink-0 items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-dim)] hover:text-[var(--text-primary)] disabled:opacity-50"
                    >
                      <span>进入</span>
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {/* Footer / optional two-step confirmation */}
        <div className="border-t border-[var(--stroke)] bg-[var(--soft)] px-4 py-3 space-y-2.5">
          <div className="text-xs text-[var(--text-dim)] truncate">
            {selectedFolder ? (
              <span>
                已点选：
                <strong className="font-medium text-[var(--ink)]">{selectedFolder.name}</strong>
              </span>
            ) : (
              <span>请明确点选一个具体文件夹（不会自动默认根目录）</span>
            )}
          </div>

          {requireConfirm && confirming && selectedFolder && (
            <div
              className="rounded-lg border px-3 py-2 text-xs leading-relaxed"
              style={{
                color: 'var(--gold)',
                borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
              }}
            >
              {confirmNotice}
            </div>
          )}

          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <button
              type="button"
              disabled={submitting || busy}
              onClick={() => {
                if (confirming) {
                  setConfirming(false);
                } else {
                  handleClose();
                }
              }}
              className="inline-flex min-h-[36px] items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-4 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50"
            >
              {confirming ? '返回重选' : '取消'}
            </button>
            <button
              type="button"
              disabled={!canSubmit}
              onClick={() => void handleCommit()}
              className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-4 py-1.5 text-xs font-semibold text-[var(--bg-root)] transition-opacity disabled:cursor-not-allowed disabled:opacity-45"
            >
              {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              <span>
                {submitting
                  ? '确认中…'
                  : requireConfirm
                    ? confirming
                      ? '确认仅用于这一笔'
                      : confirmLabel
                    : confirmLabel}
              </span>
            </button>
          </div>
        </div>
      </dialog>
    </div>
  );

  return typeof document !== 'undefined' ? createPortal(dialogNode, document.body) : dialogNode;
}
