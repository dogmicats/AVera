import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronUp, FolderSync, Loader2, RefreshCw } from 'lucide-react';
import { readInboxes, setInbox, transfersChanged } from '@/api/downloads';
import type { DownloadProvider, InboxSettings } from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface InboxPairProps { provider: DownloadProvider; disabled?: boolean; }
interface PendingPair { key: string; destLabel: string; folderName: string; libraryId: number | null; libraryName: string; }

const DANGER_BOX = { borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)', backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)' };
const GOLD_BOX = { borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)', backgroundColor: 'color-mix(in srgb, var(--gold) 9%, transparent)' };

function isConflictError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const r = err as Record<string, unknown>;
  return r.status === 409 || r.statusCode === 409 || (typeof r.code === 'string' && /conflict|revision|stale/i.test(r.code));
}

export function InboxPair({ provider, disabled = false }: InboxPairProps) {
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);
  const sessionKey = useMemo(() => `${authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon'}|${transportCfg.serverBase}`, [authUser, transportCfg]);

  const [open, setOpen] = useState(false);
  const [settings, setSettings] = useState<InboxSettings | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [conflict, setConflict] = useState(false);
  const [pending, setPending] = useState<PendingPair | null>(null);

  const mountedRef = useRef(true);
  const seqRef = useRef(0);
  const lockRef = useRef(false);
  const prevSessionRef = useRef(sessionKey);
  const bossRef = useRef(isBossMode);
  bossRef.current = isBossMode;

  const clearState = useCallback((collapse: boolean) => {
    seqRef.current += 1;
    setPending(null); setError(''); setConflict(false);
    if (collapse) { setOpen(false); setSettings(null); }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    const onHide = () => clearState(true);
    const onVis = () => { if (document.hidden) clearState(true); };
    window.addEventListener('pagehide', onHide);
    document.addEventListener('visibilitychange', onVis);
    return () => {
      mountedRef.current = false;
      window.removeEventListener('pagehide', onHide);
      document.removeEventListener('visibilitychange', onVis);
      seqRef.current += 1;
    };
  }, [clearState]);

  useEffect(() => {
    if (isBossMode || !authUser) clearState(true);
    if (prevSessionRef.current !== sessionKey) { prevSessionRef.current = sessionKey; clearState(true); }
  }, [isBossMode, authUser, sessionKey, clearState]);

  const loadInboxes = useCallback(async () => {
    if (!authUser || bossRef.current || document.hidden) return;
    const isSameSession = captureSession();
    const seq = ++seqRef.current;
    setLoading(true); setError(''); setConflict(false); setPending(null);
    try {
      const res = await readInboxes(provider.id);
      if (!mountedRef.current || !isSameSession() || seq !== seqRef.current || bossRef.current) return;
      setSettings(res);
    } catch {
      if (!mountedRef.current || !isSameSession() || seq !== seqRef.current) return;
      setError('读取片库关联失败，请点击刷新重试。');
    } finally {
      if (mountedRef.current && seq === seqRef.current) setLoading(false);
    }
  }, [authUser, captureSession, provider.id]);

  const handleConfirm = async () => {
    if (!settings || !pending || lockRef.current || bossRef.current || disabled) return;
    const isSameSession = captureSession();
    const target = pending;
    lockRef.current = true; setSaving(true); setError(''); setConflict(false);
    try {
      const updated = await setInbox(provider.id, { revision: settings.revision, key: target.key, library_id: target.libraryId });
      if (!mountedRef.current || !isSameSession() || bossRef.current) return;
      setSettings(updated); setPending(null); transfersChanged();
      pushToast(target.libraryId === null ? '已解除片库关联' : '已保存片库关联', 'accent');
    } catch (err: unknown) {
      if (!mountedRef.current || !isSameSession() || bossRef.current) return;
      const isConf = isConflictError(err);
      setPending(null); setConflict(isConf);
      setError(isConf ? '关联配置已过期，请刷新核验后再设置。' : '保存片库关联失败，请刷新确认后重试。');
      pushToast(isConf ? '关联配置已过期，请刷新核验' : '保存片库关联失败', 'danger');
    } finally {
      lockRef.current = false;
      if (mountedRef.current) setSaving(false);
    }
  };

  if (isBossMode) return null;

  const anyBusy = disabled || loading || saving;
  const boundDestinations = (settings?.destinations ?? []).filter((d) => Boolean(d.name?.trim()));
  const libraries = settings?.libraries ?? [];
  const hasStale = boundDestinations.some((d) => d.stale);

  return (
    <div className="border-t border-[var(--stroke)] pt-2.5">
      <button
        type="button"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => { if (disabled || isBossMode) return; if (open) { clearState(true); return; } setOpen(true); void loadInboxes(); }}
        className="flex w-full items-center justify-between gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 text-left text-xs disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
      >
        <span className="inline-flex min-w-0 items-center gap-1.5 font-medium text-[var(--ink)]">
          <FolderSync className="h-3.5 w-3.5 shrink-0 text-[var(--gold)]" />
          <span className="truncate">关联片库</span>
        </span>
        <span className="inline-flex shrink-0 items-center gap-1 text-[11px] text-[var(--text-dim)]">
          <span>{open ? '收起' : '展开'}</span>
          {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        </span>
      </button>

      {open && (
        <div className="mt-2.5 space-y-2.5 rounded-xl border border-[var(--stroke)] bg-[var(--card)] p-3 text-xs">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <p className="min-w-0 flex-1 text-[11px] leading-relaxed text-[var(--text-dim)]">
              选择与云盘保存目录完全对应的已挂载网盘库或 STRM 根目录，仅用于核对入库状态。
            </p>
            <button type="button" disabled={loading || saving} onClick={() => void loadInboxes()} className="inline-flex min-h-[30px] shrink-0 items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-[11px] text-[var(--text-primary)] disabled:opacity-50">
              <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} /><span>刷新</span>
            </button>
          </div>

          {loading && !settings ? (
            <div className="flex items-center justify-center gap-2 py-4 text-[var(--text-dim)]"><Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" /><span>正在读取关联设置…</span></div>
          ) : error && !settings ? (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[11px] text-[var(--danger)]" style={DANGER_BOX}>
              <span>{error}</span><button type="button" onClick={() => void loadInboxes()} className="underline">重试</button>
            </div>
          ) : settings ? (
            <>
              {hasStale && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[11px] text-[var(--gold)]" style={GOLD_BOX}>
                  <span>部分目录关联已过期，请刷新后重新核对。</span>
                  <button type="button" onClick={() => void loadInboxes()} className="underline shrink-0">刷新</button>
                </div>
              )}
              {error && (
                <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[11px] text-[var(--danger)]" style={DANGER_BOX}>
                  <span className="break-words">{error}</span>
                  {conflict && <button type="button" onClick={() => void loadInboxes()} className="shrink-0 underline">立即刷新</button>}
                </div>
              )}
              {libraries.length === 0 && (
                <p className="rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-2 text-[11px] text-[var(--text-dim)] leading-relaxed">
                  暂无可关联的已挂载网盘库或 STRM 根目录，请先在管理片源添加对应挂载。
                </p>
              )}
              {boundDestinations.length === 0 ? (
                <p className="text-[11px] text-[var(--text-dim)]">请先为该服务选定保存文件夹。</p>
              ) : (
                <div className="space-y-2">
                  {boundDestinations.map((dest) => {
                    const currentVal = dest.library_id !== null ? String(dest.library_id) : '';
                    const selectVal = pending?.key === dest.key ? (pending.libraryId !== null ? String(pending.libraryId) : '') : currentVal;
                    const missingCurrent = dest.library_id !== null && !libraries.some((l) => l.id === dest.library_id);
                    return (
                      <div key={dest.key} className="flex flex-col gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-2 sm:flex-row sm:items-center sm:justify-between">
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-medium text-[var(--ink)] break-words">{dest.label || '保存目录'}</span>
                            {dest.stale && <span className="rounded-full border border-[var(--stroke)] bg-[var(--card)] px-1.5 py-0.5 text-[10px] text-[var(--gold)]">已过期</span>}
                          </div>
                          <div className="truncate text-[11px] text-[var(--text-dim)]">{dest.name}</div>
                        </div>
                        <select
                          aria-label={`选择 ${dest.label || '保存目录'} 关联片库`}
                          disabled={anyBusy || (libraries.length === 0 && dest.library_id === null)}
                          value={selectVal}
                          onChange={(e) => {
                            const nextId = e.target.value ? Number(e.target.value) : null;
                            if (nextId === dest.library_id) { setPending(null); return; }
                            const lib = nextId !== null ? libraries.find((l) => l.id === nextId) : null;
                            if (lib && lib.used && lib.id !== dest.library_id) return;
                            setError('');
                            setPending({ key: dest.key, destLabel: dest.label || '保存目录', folderName: dest.name, libraryId: nextId, libraryName: lib?.name ?? '' });
                          }}
                          className="min-h-[32px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50 sm:w-52"
                        >
                          <option value="">不关联（解除）</option>
                          {missingCurrent && <option value={currentVal}>已失效片库（请解除或重选）</option>}
                          {libraries.map((lib) => {
                            const taken = lib.used && lib.id !== dest.library_id;
                            return <option key={lib.id} value={String(lib.id)} disabled={taken}>{lib.name}{taken ? '（已被其他目录使用）' : ''}</option>;
                          })}
                        </select>
                      </div>
                    );
                  })}
                </div>
              )}

              {pending && (
                <div role="region" aria-label="确认关联片库" className="space-y-2 rounded-xl border p-3" style={GOLD_BOX}>
                  <div className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--gold)]" />
                    <div className="min-w-0 space-y-1">
                      <p className="font-medium text-[var(--ink)] break-words">
                        {pending.libraryId === null ? `确认解除「${pending.destLabel}」的片库关联？` : `确认将「${pending.destLabel}（${pending.folderName}）」关联到「${pending.libraryName}」？`}
                      </p>
                      <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">只关联核对，目录应完全对应，不会扫描、下载或改动文件。</p>
                    </div>
                  </div>
                  <div className="flex flex-wrap justify-end gap-2">
                    <button type="button" disabled={saving} onClick={() => setPending(null)} className="min-h-[32px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50">取消</button>
                    <button type="button" disabled={saving} onClick={() => void handleConfirm()} className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3.5 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50">
                      {saving && <Loader2 className="h-3 w-3 animate-spin" />}
                      <span>{saving ? '保存中' : pending.libraryId === null ? '确认解除' : '确认关联'}</span>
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
