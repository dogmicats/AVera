import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { AlertTriangle, KeyRound, Loader2, ShieldAlert, X } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { connectDownloadProvider, transfersChanged } from '@/api/downloads';
import type { AccountSetup, DownloadProvider } from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface AccountConnectProps {
  provider: DownloadProvider;
  setup: AccountSetup;
  disabled?: boolean;
  onProviderUpdated: (provider: DownloadProvider) => void;
}

const DANGER_BOX = {
  borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
  backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
};
const GOLD_BTN = {
  borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
  backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
};

function isLocalHostname(hostname: string): boolean {
  const h = hostname.trim().toLowerCase().replace(/^\[|\]$/g, '');
  return h === 'localhost' || h === '127.0.0.1' || h === '::1' || h.endsWith('.localhost');
}

function isSecureTransportUrl(raw: string): boolean {
  try {
    const u = new URL(raw.trim());
    return u.protocol === 'https:' || (u.protocol === 'http:' && isLocalHostname(u.hostname));
  } catch {
    return false;
  }
}

function isClientChannelSecure(mode: string, serverBase: string): boolean {
  if (mode === 'demo' || typeof window === 'undefined') return false;
  const pageSecure =
    window.location.protocol === 'https:' ||
    window.location.protocol === 'tauri:' ||
    isLocalHostname(window.location.hostname);
  if (!pageSecure) return false;
  const base = serverBase.trim();
  if (mode === 'proxy' || !base || base === '.' || base === './') return true;
  if (!isSecureTransportUrl(base)) return false;
  const active = transport.resolveUpstreamWebUrl().trim();
  if (active && active !== '.' && active !== './' && !isSecureTransportUrl(active)) return false;
  return true;
}

function isValidHttpsEndpoint(raw: string): boolean {
  try {
    const u = new URL(raw.trim());
    return u.protocol === 'https:' && Boolean(u.hostname) && !u.username && !u.password &&
      u.pathname === '/' && !u.search && !u.hash;
  } catch {
    return false;
  }
}

export function AccountConnect({ provider, setup, disabled = false, onProviderUpdated }: AccountConnectProps) {
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);
  const sessionKey = useMemo(
    () => `${authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon'}|${transportCfg.serverBase}`,
    [authUser, transportCfg],
  );
  const secureChannel = useMemo(
    () => isClientChannelSecure(transportCfg.mode, transportCfg.serverBase),
    [transportCfg.mode, transportCfg.serverBase],
  );

  const [open, setOpen] = useState(false);
  const [driver, setDriver] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState('');

  const endpointRef = useRef<HTMLInputElement | null>(null);
  const usernameRef = useRef<HTMLInputElement | null>(null);
  const passwordRef = useRef<HTMLInputElement | null>(null);
  const otpRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const lockRef = useRef(false);
  const mountedRef = useRef(true);
  const prevSessionRef = useRef(sessionKey);
  const bossRef = useRef(isBossMode);
  bossRef.current = isBossMode;

  const wipeSecrets = useCallback((wipeAll: boolean) => {
    if (passwordRef.current) passwordRef.current.value = '';
    if (otpRef.current) otpRef.current.value = '';
    if (wipeAll) {
      if (endpointRef.current) endpointRef.current.value = '';
      if (usernameRef.current) usernameRef.current.value = '';
    }
  }, []);

  const closeAndClear = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    wipeSecrets(true);
    setDriver('');
    setConfirmed(false);
    setFeedback('');
    setSubmitting(false);
    setOpen(false);
  }, [wipeSecrets]);

  useEffect(() => {
    mountedRef.current = true;
    const onHide = () => closeAndClear();
    const onVis = () => { if (document.hidden) closeAndClear(); };
    window.addEventListener('pagehide', onHide);
    document.addEventListener('visibilitychange', onVis);
    return () => {
      mountedRef.current = false;
      window.removeEventListener('pagehide', onHide);
      document.removeEventListener('visibilitychange', onVis);
      abortRef.current?.abort();
      abortRef.current = null;
      wipeSecrets(true);
    };
  }, [closeAndClear, wipeSecrets]);

  useEffect(() => {
    if (isBossMode || !authUser) closeAndClear();
    if (prevSessionRef.current !== sessionKey) {
      prevSessionRef.current = sessionKey;
      closeAndClear();
    }
  }, [isBossMode, authUser, sessionKey, closeAndClear]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !submitting) closeAndClear(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, submitting, closeAndClear]);

  if (provider.authorization !== 'account' || !setup) return null;

  const drivers = Array.isArray(setup.drivers) ? setup.drivers.filter(Boolean) : [];
  const label = provider.state === 'waiting_login' ? '连接账号' : '重新连接';

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (lockRef.current || disabled || bossRef.current || !authUser) return;
    if (!isClientChannelSecure(transportCfg.mode, transportCfg.serverBase)) {
      setFeedback('当前为明文局域网连接，请改用 HTTPS 或本机访问后再提交。');
      return;
    }
    const endpoint = endpointRef.current?.value.trim() ?? '';
    const username = usernameRef.current?.value.trim() ?? '';
    const password = passwordRef.current?.value ?? '';
    const otp = otpRef.current?.value.trim() ?? '';
    if (!isValidHttpsEndpoint(endpoint)) {
      setFeedback('请输入有效的 HTTPS 服务地址，只保留域名和端口，去掉账号、页面路径和参数。');
      return;
    }
    if (!username || !password) {
      setFeedback('请输入专用普通用户名与密码。');
      return;
    }
    if (!driver || (drivers.length > 0 && !drivers.includes(driver))) {
      setFeedback('请选择云盘驱动。');
      return;
    }
    if (!confirmed) {
      setFeedback('请先勾选确认已核对连接条件。');
      return;
    }

    const isSameSession = captureSession();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    lockRef.current = true;
    setSubmitting(true);
    setFeedback('');

    try {
      const res = await connectDownloadProvider(
        provider.id,
        { endpoint, username, password, otp, driver, revision: setup.revision, confirm: true },
        ctrl.signal,
      );
      if (!mountedRef.current || ctrl.signal.aborted || !isSameSession() || bossRef.current) return;
      if (res?.connected) {
        const nextProvider = res.provider;
        closeAndClear();
        if (nextProvider) onProviderUpdated(nextProvider);
        else transfersChanged();
        pushToast('账号已连接，请在下方选择保存目录', 'accent');
      } else {
        setFeedback(res?.reason?.trim() || '连接未通过，请核对地址、账号及条件后重试。');
      }
    } catch {
      if (!mountedRef.current || ctrl.signal.aborted || !isSameSession() || bossRef.current) return;
      setFeedback('连接未能完成，请检查服务地址和网络后重试。');
    } finally {
      wipeSecrets(false);
      if (abortRef.current === ctrl) abortRef.current = null;
      lockRef.current = false;
      if (mountedRef.current) setSubmitting(false);
    }
  };

  return (
    <>
      <button
        type="button"
        disabled={disabled || isBossMode}
        onClick={() => { if (!disabled && !isBossMode) { setFeedback(''); setDriver(''); setConfirmed(false); setOpen(true); } }}
        className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--gold)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
        style={GOLD_BTN}
      >
        <KeyRound className="h-3.5 w-3.5" />
        <span>{label}</span>
      </button>

      {open && !isBossMode && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4">
          <div aria-hidden="true" onClick={() => { if (!submitting) closeAndClear(); }} className="fixed inset-0 bg-[var(--bg-root)] opacity-80" />
          <dialog open aria-modal="true" aria-labelledby="account-connect-title" className="relative z-10 m-0 flex max-h-[88vh] w-full max-w-md flex-col overflow-hidden rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-0 text-[var(--text-primary)] shadow-2xl">
            <div className="flex items-start justify-between gap-2 border-b border-[var(--stroke)] px-4 py-3">
              <div className="min-w-0">
                <h3 id="account-connect-title" className="text-sm font-semibold text-[var(--ink)] break-words">
                  {label} · {provider.name || '下载服务'}
                </h3>
                <p className="text-[11px] text-[var(--text-dim)]">凭据仅用于本次验证，不会保存在浏览器。</p>
              </div>
              <button type="button" disabled={submitting} aria-label="关闭" onClick={closeAndClear} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-[var(--text-dim)]">
                <X className="h-4 w-4" />
              </button>
            </div>

            <form onSubmit={(e) => void handleSubmit(e)} autoComplete="off" className="flex-1 space-y-3 overflow-y-auto px-4 py-3 text-xs">
              {!secureChannel && (
                <div role="alert" className="flex items-start gap-2 rounded-xl border p-2.5 text-[var(--danger)]" style={DANGER_BOX}>
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
                  <span className="leading-relaxed">检测到明文局域网连接，已禁用此表单。请使用 HTTPS 或本机访问后再连接账号。</span>
                </div>
              )}

              {setup.instructions?.trim() && (
                <div className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-2.5 text-[11px] leading-relaxed text-[var(--text-dim)] whitespace-pre-line break-words">
                  {setup.instructions.trim()}
                </div>
              )}

              <label className="block space-y-1">
                <span className="text-[11px] text-[var(--text-dim)]">本人服务 HTTPS 地址</span>
                <input ref={endpointRef} type="url" name="endpoint" autoComplete="off" spellCheck={false} disabled={!secureChannel || submitting} placeholder="仅接受 HTTPS 地址" className="min-h-[36px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50" />
              </label>

              <label className="block space-y-1">
                <span className="text-[11px] text-[var(--text-dim)]">专用普通用户名</span>
                <input ref={usernameRef} type="text" name="username" autoComplete="off" spellCheck={false} disabled={!secureChannel || submitting} placeholder="请输入专用普通账号" className="min-h-[36px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50" />
              </label>

              <label className="block space-y-1">
                <span className="text-[11px] text-[var(--text-dim)]">密码</span>
                <input ref={passwordRef} type="password" name="password" autoComplete="new-password" disabled={!secureChannel || submitting} placeholder="请输入密码" className="min-h-[36px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50" />
              </label>

              <label className="block space-y-1">
                <span className="text-[11px] text-[var(--text-dim)]">二次验证码（如有）</span>
                <input ref={otpRef} type="password" inputMode="numeric" name="otp" autoComplete="one-time-code" disabled={!secureChannel || submitting} placeholder="未开启可留空" className="min-h-[36px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50" />
              </label>

              <label className="block space-y-1">
                <span className="text-[11px] text-[var(--text-dim)]">云盘驱动</span>
                <select value={driver} onChange={(e) => setDriver(e.target.value)} disabled={!secureChannel || submitting || drivers.length === 0} className="min-h-[36px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50">
                  <option value="">请选择云盘驱动</option>
                  {drivers.map((d) => <option key={d} value={d}>{d}</option>)}
                </select>
              </label>

              <label className="flex items-start gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-2 text-[11px] text-[var(--text-primary)]">
                <input type="checkbox" checked={confirmed} disabled={!secureChannel || submitting} onChange={(e) => setConfirmed(e.target.checked)} className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span className="leading-relaxed">我已核对以上专用目录与重试条件，确认连接本人服务账号。</span>
              </label>

              {feedback && (
                <div role="alert" className="flex items-start gap-2 rounded-lg border px-2.5 py-2 text-[11px] text-[var(--danger)]" style={DANGER_BOX}>
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span className="break-words">{feedback}</span>
                </div>
              )}

              <div className="flex flex-col-reverse gap-2 border-t border-[var(--stroke)] pt-3 sm:flex-row sm:justify-end">
                <button type="button" disabled={submitting} onClick={closeAndClear} className="min-h-[36px] rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-4 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50">取消</button>
                <button type="submit" disabled={!secureChannel || submitting || !confirmed || !driver} className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-4 py-1.5 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-45">
                  {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  <span>{submitting ? '验证中' : '验证并连接'}</span>
                </button>
              </div>
            </form>
          </dialog>
        </div>
      )}
    </>
  );
}
