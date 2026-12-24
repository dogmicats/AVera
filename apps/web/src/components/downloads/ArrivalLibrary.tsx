import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, ChevronDown, ChevronUp, FolderSync, Loader2, RefreshCw } from 'lucide-react';
import { pairTaskArrival, readTaskArrival } from '@/api/downloads';
import type { ArrivalLibraryPlan } from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface ArrivalLibraryProps {
  taskId: string;
  disabled?: boolean;
  autoOpen?: boolean;
  onPaired: () => void;
  onOpenChange?: (open: boolean) => void;
}

const DANGER_BOX = {
  borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
  backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
};
const GOLD_BTN = {
  color: 'var(--gold)',
  borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
  backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
};

function getStatus(err: unknown): number | null {
  if (!err || typeof err !== 'object') return null;
  const r = err as Record<string, unknown>;
  if (typeof r.status === 'number') return r.status;
  if (typeof r.statusCode === 'number') return r.statusCode;
  return null;
}

export function ArrivalLibrary({
  taskId,
  disabled = false,
  autoOpen = false,
  onPaired,
  onOpenChange,
}: ArrivalLibraryProps) {
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);
  const isDemo = transportCfg.mode === 'demo';
  const sessionKey = useMemo(
    () => `${authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon'}|${transportCfg.serverBase}`,
    [authUser, transportCfg],
  );

  const [open, setOpen] = useState(autoOpen);
  const autoLoadedRef = useRef(false);
  const [plan, setPlan] = useState<ArrivalLibraryPlan | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [savingId, setSavingId] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [stale, setStale] = useState(false);

  const mountedRef = useRef(true);
  const seqRef = useRef(0);
  const lockRef = useRef(false);
  const prevSessionRef = useRef(sessionKey);
  const bossRef = useRef(isBossMode);
  bossRef.current = isBossMode;
  const onOpenChangeRef = useRef(onOpenChange);
  onOpenChangeRef.current = onOpenChange;

  const clear = useCallback((collapse: boolean) => {
    seqRef.current += 1;
    setSelectedId(null);
    setError('');
    setStale(false);
    if (collapse) {
      setOpen(false);
      setPlan(null);
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    const onHide = () => clear(true);
    const onVis = () => {
      if (document.hidden) clear(true);
    };
    window.addEventListener('pagehide', onHide);
    document.addEventListener('visibilitychange', onVis);
    return () => {
      mountedRef.current = false;
      seqRef.current += 1;
      window.removeEventListener('pagehide', onHide);
      document.removeEventListener('visibilitychange', onVis);
      onOpenChangeRef.current?.(false);
    };
  }, [clear]);

  useEffect(() => {
    if (!authUser || isBossMode || isDemo) clear(true);
    if (prevSessionRef.current !== sessionKey) {
      prevSessionRef.current = sessionKey;
      clear(true);
    }
  }, [authUser, isBossMode, isDemo, sessionKey, clear]);

  useEffect(() => {
    onOpenChangeRef.current?.(open);
  }, [open]);

  const loadPlan = useCallback(async () => {
    if (!authUser || isDemo || bossRef.current || document.hidden) return;
    const isSameSession = captureSession();
    const seq = ++seqRef.current;
    setLoading(true);
    setError('');
    setStale(false);
    try {
      const res = await readTaskArrival(taskId);
      if (!mountedRef.current || seq !== seqRef.current) return;
      if (!isSameSession() || bossRef.current || document.hidden) {
        clear(true);
        return;
      }
      const libs = Array.isArray(res.libraries) ? res.libraries : [];
      const suggested = libs.filter((l) => l.suggested);
      setPlan({ ...res, libraries: libs });
      // Preselect only when there is a single suggested library; never guess otherwise.
      setSelectedId(suggested.length === 1 ? suggested[0].id : null);
    } catch {
      if (!mountedRef.current || !isSameSession() || seq !== seqRef.current) return;
      setPlan(null);
      setError('读取可选片库失败，请稍后重试。');
    } finally {
      if (mountedRef.current && seq === seqRef.current) setLoading(false);
    }
  }, [authUser, isDemo, captureSession, taskId, clear]);

  useEffect(() => {
    if (autoOpen && !autoLoadedRef.current && authUser && !isBossMode && !isDemo) {
      autoLoadedRef.current = true;
      setOpen(true);
      void loadPlan();
    }
  }, [autoOpen, authUser, isBossMode, isDemo, loadPlan]);

  const handleConfirm = async (libraryId: number) => {
    if (!plan || !authUser || isDemo || bossRef.current || disabled || lockRef.current) return;
    const isSameSession = captureSession();
    const seq = ++seqRef.current;
    lockRef.current = true;
    setSavingId(libraryId);
    setError('');
    setStale(false);
    try {
      const res = await pairTaskArrival(taskId, plan.revision, libraryId);
      if (!mountedRef.current || seq !== seqRef.current) return;
      if (!isSameSession() || bossRef.current || document.hidden) {
        clear(true);
        return;
      }
      if (!res?.ok) {
        setError('未能保存对应片库，请刷新列表核对。');
        return;
      }
      clear(true);
      pushToast('已选定对应片库，系统将自动核对', 'accent');
      onPaired();
    } catch (err) {
      if (!mountedRef.current || seq !== seqRef.current || !isSameSession()) return;
      const status = getStatus(err);
      if (status === 409) {
        setStale(true);
        setError('目录状态已更新，请刷新后重选。');
      } else if (status === 403 || status === 404) {
        clear(true);
        pushToast('当前无法关联该任务，请刷新列表核对', 'info');
        onPaired();
      } else {
        setError('关联未完成，请刷新后重试。');
      }
    } finally {
      lockRef.current = false;
      if (mountedRef.current) setSavingId(null);
    }
  };

  if (!authUser || authUser.role !== 'admin' || isBossMode || isDemo) return null;

  const libs = plan?.libraries ?? [];
  const suggestedCount = libs.filter((l) => l.suggested).length;
  const anyBusy = disabled || loading || savingId !== null;
  const selectedLib = selectedId !== null ? libs.find((l) => l.id === selectedId) ?? null : null;

  return (
    <div className="space-y-2">
      <button
        type="button"
        aria-expanded={open}
        disabled={disabled || savingId !== null}
        onClick={() => {
          if (disabled || savingId !== null || isBossMode) return;
          if (open) {
            clear(true);
            return;
          }
          setOpen(true);
          void loadPlan();
        }}
        className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
        style={GOLD_BTN}
      >
        <FolderSync className="h-3.5 w-3.5 shrink-0" />
        <span>选择对应片库</span>
        {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
      </button>

      {open && (
        <div className="rounded-xl border border-[var(--stroke)] bg-[var(--card)] p-3 space-y-2.5 text-xs">
          {loading && !plan ? (
            <div className="flex items-center gap-2 py-2 text-[var(--text-dim)]">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--gold)]" />
              <span>正在读取可选片库…</span>
            </div>
          ) : error && !plan ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-[11px] text-[var(--danger)]"
              style={DANGER_BOX}
            >
              <span>{error}</span>
              <button type="button" onClick={() => void loadPlan()} className="underline shrink-0">
                重试
              </button>
            </div>
          ) : plan ? (
            <>
              <div className="space-y-0.5 text-[11px] text-[var(--text-dim)] leading-relaxed">
                <p className="text-[var(--ink)] font-medium break-words">
                  云端目录：{plan.folder || '当前文件夹'}
                  {plan.count > 0 ? `（${plan.count} 笔已完成待核对）` : ''}
                </p>
                <p>
                  同账号的这个文件夹以后自动核对。只查片库记录，不扫描、不下载、不改原片。
                </p>
              </div>

              {error && (
                <div
                  role="alert"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-[11px] text-[var(--danger)]"
                  style={DANGER_BOX}
                >
                  <span className="inline-flex items-start gap-1.5 min-w-0">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span className="break-words">{error}</span>
                  </span>
                  {stale && (
                    <button
                      type="button"
                      disabled={anyBusy}
                      onClick={() => void loadPlan()}
                      className="inline-flex shrink-0 items-center gap-1 underline"
                    >
                      <RefreshCw className="h-3 w-3" />
                      <span>刷新</span>
                    </button>
                  )}
                </div>
              )}

              {libs.length === 0 ? (
                <div className="flex flex-col gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] p-2.5 sm:flex-row sm:items-center sm:justify-between">
                  <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                    暂无可选片库。请先在管理片源添加该网盘目录对应的已挂载片库，再回来核对。
                  </p>
                  <Link
                    to="/admin?tab=sources"
                    className="inline-flex min-h-[30px] shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink)]"
                  >
                    去管理片源
                  </Link>
                </div>
              ) : libs.length <= 3 ? (
                <div className="flex flex-wrap items-center gap-2">
                  {libs.map((lib) => {
                    const isPrimary = lib.suggested && suggestedCount === 1;
                    const isSaving = savingId === lib.id;
                    return (
                      <button
                        key={lib.id}
                        type="button"
                        disabled={anyBusy}
                        onClick={() => void handleConfirm(lib.id)}
                        className="inline-flex min-h-[34px] max-w-full items-center gap-1.5 rounded-lg border px-3 py-1 text-xs font-medium disabled:opacity-50"
                        style={
                          isPrimary
                            ? {
                                backgroundColor: 'var(--gold)',
                                borderColor: 'var(--gold)',
                                color: 'var(--bg-root)',
                              }
                            : {
                                backgroundColor: 'var(--soft)',
                                borderColor: 'var(--stroke)',
                                color: 'var(--text-primary)',
                              }
                        }
                      >
                        {isSaving && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />}
                        <span className="truncate">
                          用「{lib.name}」核对{isPrimary ? '（推荐）' : ''}
                        </span>
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    disabled={anyBusy}
                    onClick={() => clear(true)}
                    className="min-h-[34px] rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-xs text-[var(--text-dim)] disabled:opacity-50"
                  >
                    取消
                  </button>
                </div>
              ) : (
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                  <select
                    aria-label="选择对应片库"
                    disabled={anyBusy}
                    value={selectedId !== null ? String(selectedId) : ''}
                    onChange={(e) => {
                      const val = e.target.value ? Number(e.target.value) : null;
                      setSelectedId(val);
                      setError('');
                    }}
                    className="min-h-[34px] flex-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50"
                  >
                    <option value="">请选择对应片库</option>
                    {libs.map((lib) => (
                      <option key={lib.id} value={String(lib.id)}>
                        {lib.name}
                        {lib.suggested && suggestedCount === 1 ? '（推荐）' : ''}
                      </option>
                    ))}
                  </select>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={anyBusy || !selectedLib}
                      onClick={() => {
                        if (selectedLib) void handleConfirm(selectedLib.id);
                      }}
                      className="inline-flex min-h-[34px] flex-1 items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:cursor-not-allowed disabled:opacity-45 sm:flex-initial"
                    >
                      {savingId !== null && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      <span className="truncate">
                        {selectedLib ? `用「${selectedLib.name}」核对` : '确认核对'}
                      </span>
                    </button>
                    <button
                      type="button"
                      disabled={anyBusy}
                      onClick={() => clear(true)}
                      className="min-h-[34px] rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-xs text-[var(--text-dim)] disabled:opacity-50"
                    >
                      取消
                    </button>
                  </div>
                </div>
              )}
            </>
          ) : null}
        </div>
      )}
    </div>
  );
}
