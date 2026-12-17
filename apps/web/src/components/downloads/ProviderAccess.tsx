import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Folder,
  FolderOpen,
  HardDrive,
  Loader2,
  QrCode,
  RefreshCw,
  X,
} from 'lucide-react';
import {
  listDownloadFolders,
  pollLogin,
  refreshDownloadProvider,
  setDestination,
  startLogin,
} from '@/api/downloads';
import type { Destination, DownloadProvider, LoginStatus } from '@/api/downloads';
import { AccountConnect } from './AccountConnect';
import { FolderRules } from './FolderRules';
import { InboxPair } from './InboxPair';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface ProviderAccessProps {
  providers: DownloadProvider[];
  onProviderUpdated: (provider: DownloadProvider) => void;
  disabled?: boolean;
  focusProviderId?: string | null;
  focusToken?: number;
}

const POLL_INTERVAL_MS = 3000;
const DEFAULT_LOGIN_TTL_SEC = 180;
const MAX_LOGIN_TTL_SEC = 300;
const MIN_LOGIN_TTL_SEC = 15;
const SAFE_PNG_DATA_URL_RE = /^data:image\/png;base64,[A-Za-z0-9+/=\s]+$/;

const EXPIRED_EXPLANATION =
  '本次登录二维码已过期并已自动清除。为保障账号安全，系统不会自动续期或重发，请手动点击「扫码登录」重新获取。';
const MISMATCH_EXPLANATION =
  '扫码登录的账号与该服务原绑定账号不一致，系统已拦截本次授权以防目录与任务错乱。请换回原账号后重新点击「扫码登录」。';

interface ActiveLoginSession {
  providerId: string;
  providerName: string;
  loginId: string;
  qrDataUrl: string;
  expiresAt: number;
  statusText: string;
}

interface LoginFeedback {
  providerId: string;
  tone: 'gold' | 'danger' | 'neutral';
  message: string;
}

interface FolderDialogState {
  providerId: string;
  providerName: string;
  destKey: string;
  destLabel: string;
  currentBoundName: string;
  waitingCount: number;
  waitingRevision?: string;
  stack: Destination[];
  items: Destination[];
  selectedFolder: Destination | null;
  loading: boolean;
  saving: boolean;
  error: string | null;
}

function isConflictError(err: unknown): boolean {
  return (
    typeof err === 'object' &&
    err !== null &&
    'status' in err &&
    (err as { status?: unknown }).status === 409
  );
}

type BusyAction =
  | { kind: 'refresh'; providerId: string }
  | { kind: 'login'; providerId: string }
  | { kind: 'destination'; providerId: string; destKey: string };

function getSafeQrDataUrl(raw?: string): string | null {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed || !SAFE_PNG_DATA_URL_RE.test(trimmed)) return null;
  return trimmed;
}

function formatBytes(bytes?: number): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '未获取';
  if (bytes === 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value >= 100 || idx === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[idx]}`;
}

function formatProviderName(provider: DownloadProvider): string {
  const trimmedId = provider.id.trim();
  const trimmedName = provider.name.trim();
  if (trimmedName && trimmedName.toLowerCase() !== trimmedId.toLowerCase()) {
    return trimmedName;
  }
  switch (trimmedId.toLowerCase()) {
    case 'pending':
      return '原选择（等资源）';
    case 'bridge':
      return '旧工具';
    default:
      return trimmedName || trimmedId;
  }
}

function formatProviderState(state: string): {
  label: string;
  hint: string;
  tone: 'gold' | 'danger' | 'neutral';
  unavailable: boolean;
} {
  switch (state.trim().toLowerCase()) {
    case 'ready':
      return { label: '已就绪', hint: '', tone: 'neutral', unavailable: false };
    case 'waiting_login':
      return {
        label: '待登录',
        hint: '请点击「扫码登录」完成授权。',
        tone: 'gold',
        unavailable: false,
      };
    case 'waiting_destination':
      return {
        label: '待选目录',
        hint: '请在下方为目标项明确点选文件夹。',
        tone: 'gold',
        unavailable: false,
      };
    case 'waiting_quota':
      return {
        label: '配额不足',
        hint: '当前服务配额不足，请等待配额恢复后刷新状态。',
        tone: 'gold',
        unavailable: false,
      };
    case 'waiting_space':
      return {
        label: '空间不足',
        hint: '可用存储空间不足，请清理空间后刷新状态。',
        tone: 'gold',
        unavailable: false,
      };
    case 'unavailable':
      return {
        label: '暂不可用',
        hint: '原工具插件未就绪，请等待原工具恢复，不要改投其他工具。',
        tone: 'danger',
        unavailable: true,
      };
    default:
      return { label: '状态待确认', hint: '', tone: 'neutral', unavailable: false };
  }
}

function classifyLoginStatus(
  res: LoginStatus,
): 'success' | 'mismatch' | 'expired' | 'cancelled' | 'failed' | 'scanned' | 'pending' | 'unknown' {
  const code = (res.code ?? '').trim().toLowerCase();
  const state = (res.state ?? '').trim().toLowerCase();
  if (code === 'account_mismatch' || state === 'account_mismatch') return 'mismatch';
  if (
    state === 'completed' ||
    state === 'success' ||
    state === 'succeeded' ||
    state === 'authenticated' ||
    state === 'authorized' ||
    state === 'logged_in' ||
    state === 'ready' ||
    state === 'done' ||
    state === 'ok'
  ) {
    return 'success';
  }
  if (state === 'expired' || state === 'timeout' || code === 'expired') return 'expired';
  if (state === 'cancelled' || state === 'canceled' || state === 'rejected' || state === 'denied') {
    return 'cancelled';
  }
  if (state === 'failed' || state === 'error') return 'failed';
  if (state === 'scanned' || state === 'confirming' || state === 'confirmed_pending') {
    return 'scanned';
  }
  if (
    state === 'pending' ||
    state === 'waiting' ||
    state === 'waiting_scan' ||
    state === 'qr_ready' ||
    state === 'qr' ||
    state === 'init' ||
    state === 'in_progress' ||
    state === 'checking' ||
    state === 'created' ||
    state === 'polling'
  ) {
    return 'pending';
  }
  return 'unknown';
}

function clampLoginTtlSec(raw?: number): number {
  if (typeof raw !== 'number' || !Number.isFinite(raw) || raw <= 0) {
    return DEFAULT_LOGIN_TTL_SEC;
  }
  return Math.min(MAX_LOGIN_TTL_SEC, Math.max(MIN_LOGIN_TTL_SEC, Math.floor(raw)));
}

export function ProviderAccess({
  providers,
  onProviderUpdated,
  disabled = false,
  focusProviderId = null,
  focusToken = 0,
}: ProviderAccessProps) {
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);

  const sessionKey = useMemo(() => {
    const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
    const serverAddr = transportCfg.serverBase;
    return `${accountKey}|${serverAddr}`;
  }, [authUser, transportCfg]);

  // All transient personal state lives strictly in local useState (never persisted).
  const [busyAction, setBusyAction] = useState<BusyAction | null>(null);
  const [loginSession, setLoginSession] = useState<ActiveLoginSession | null>(null);
  const [loginFeedback, setLoginFeedback] = useState<LoginFeedback | null>(null);
  const [checkedExternalIds, setCheckedExternalIds] = useState<string[]>([]);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [folderDialog, setFolderDialog] = useState<FolderDialogState | null>(null);

  const mountedRef = useRef(true);
  const actionLockRef = useRef(false);
  const loginSeqRef = useRef(0);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pollInFlightRef = useRef(false);
  const folderSeqRef = useRef(0);
  const providerCardRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const prevSessionKeyRef = useRef(sessionKey);
  const bossModeRef = useRef(isBossMode);
  bossModeRef.current = isBossMode;

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    pollInFlightRef.current = false;
  }, []);

  const clearTransientState = useCallback(
    (clearFeedback: boolean) => {
      stopPolling();
      loginSeqRef.current += 1;
      folderSeqRef.current += 1;
      setLoginSession(null);
      setFolderDialog(null);
      if (clearFeedback) {
        setLoginFeedback(null);
        setCheckedExternalIds([]);
      }
    },
    [stopPolling],
  );

  // Clear QR/login/folder state on unmount, page leave, or page becoming hidden.
  useEffect(() => {
    mountedRef.current = true;
    const handlePageHide = () => {
      clearTransientState(true);
    };
    const handleVisibilityChange = () => {
      if (document.hidden) {
        clearTransientState(true);
      }
    };
    window.addEventListener('pagehide', handlePageHide);
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      mountedRef.current = false;
      window.removeEventListener('pagehide', handlePageHide);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      if (pollTimerRef.current !== null) {
        clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      pollInFlightRef.current = false;
      loginSeqRef.current += 1;
      folderSeqRef.current += 1;
    };
  }, [clearTransientState]);

  // Immediately clear transient state when privacy mask turns on.
  useEffect(() => {
    if (isBossMode) {
      clearTransientState(true);
    }
  }, [isBossMode, clearTransientState]);

  // Immediately clear transient state when account or server address changes or signs out.
  useEffect(() => {
    if (prevSessionKeyRef.current !== sessionKey || !authUser) {
      prevSessionKeyRef.current = sessionKey;
      clearTransientState(true);
    }
  }, [sessionKey, authUser, clearTransientState]);

  useEffect(() => {
    if (!focusProviderId || isBossMode) return;
    const el = providerCardRefs.current.get(focusProviderId);
    if (!el) return;
    const frame = window.requestAnimationFrame(() =>
      el.scrollIntoView({ behavior: 'smooth', block: 'nearest' }),
    );
    return () => window.cancelAnimationFrame(frame);
  }, [focusProviderId, focusToken, isBossMode]);

  // Clear transient state if its target provider is no longer present.
  useEffect(() => {
    const ids = new Set(providers.map((p) => p.id));
    if (loginSession && !ids.has(loginSession.providerId)) {
      stopPolling();
      loginSeqRef.current += 1;
      setLoginSession(null);
    }
    if (folderDialog && !ids.has(folderDialog.providerId)) {
      folderSeqRef.current += 1;
      setFolderDialog(null);
    }
  }, [providers, loginSession, folderDialog, stopPolling]);

  // Local 1-second timer to update countdown and immediately wipe expired QR state.
  useEffect(() => {
    if (!loginSession) return;
    const isSameSession = captureSession();
    const tick = () => {
      if (!mountedRef.current) return;
      if (!isSameSession() || bossModeRef.current || document.hidden) {
        clearTransientState(true);
        return;
      }
      const now = Date.now();
      setNowMs(now);
      if (now >= loginSession.expiresAt) {
        const expiredProviderId = loginSession.providerId;
        stopPolling();
        loginSeqRef.current += 1;
        setLoginSession(null);
        setLoginFeedback({
          providerId: expiredProviderId,
          tone: 'gold',
          message: EXPIRED_EXPLANATION,
        });
      }
    };
    tick();
    const timer = setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [loginSession, captureSession, clearTransientState, stopPolling]);

  // Close folder dialog on Escape key when not saving.
  useEffect(() => {
    if (!folderDialog) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !folderDialog.saving) {
        folderSeqRef.current += 1;
        setFolderDialog(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [folderDialog]);

  const syncProviderAfterLogin = useCallback(
    async (providerId: string, isSameSession: () => boolean) => {
      if (actionLockRef.current) {
        if (mountedRef.current) {
          setLoginFeedback({
            providerId,
            tone: 'neutral',
            message: '登录已完成，请点击「刷新状态」更新账号与配额。',
          });
        }
        return;
      }
      actionLockRef.current = true;
      setBusyAction({ kind: 'refresh', providerId });
      try {
        const updated = await refreshDownloadProvider(providerId);
        if (!mountedRef.current || !isSameSession() || bossModeRef.current) return;
        onProviderUpdated(updated);
        setLoginFeedback({
          providerId,
          tone: 'neutral',
          message: '登录已完成，服务状态已更新。',
        });
      } catch {
        if (mountedRef.current && isSameSession() && !bossModeRef.current) {
          setLoginFeedback({
            providerId,
            tone: 'neutral',
            message: '登录已完成，但同步状态未成功，请手动点击「刷新状态」。',
          });
        }
      } finally {
        actionLockRef.current = false;
        if (mountedRef.current) {
          setBusyAction(null);
        }
      }
    },
    [onProviderUpdated],
  );

  const scheduleNextPoll = useCallback(
    (
      providerId: string,
      loginId: string,
      expiresAt: number,
      seq: number,
      isSameSession: () => boolean,
    ) => {
      stopPolling();
      if (expiresAt - Date.now() <= 500) {
        if (mountedRef.current && seq === loginSeqRef.current) {
          loginSeqRef.current += 1;
          setLoginSession(null);
          setLoginFeedback({
            providerId,
            tone: 'gold',
            message: EXPIRED_EXPLANATION,
          });
        }
        return;
      }

      pollTimerRef.current = setTimeout(async () => {
        pollTimerRef.current = null;
        if (!mountedRef.current || seq !== loginSeqRef.current) return;
        if (!isSameSession() || bossModeRef.current || document.hidden) {
          clearTransientState(true);
          return;
        }
        if (Date.now() >= expiresAt) {
          loginSeqRef.current += 1;
          setLoginSession(null);
          setLoginFeedback({
            providerId,
            tone: 'gold',
            message: EXPIRED_EXPLANATION,
          });
          return;
        }
        if (pollInFlightRef.current) return;

        pollInFlightRef.current = true;
        try {
          const res = await pollLogin(providerId, loginId);
          pollInFlightRef.current = false;
          if (!mountedRef.current || seq !== loginSeqRef.current) return;
          if (!isSameSession() || bossModeRef.current || document.hidden) {
            clearTransientState(true);
            return;
          }

          const outcome = classifyLoginStatus(res);
          if (outcome === 'success') {
            loginSeqRef.current += 1;
            setLoginSession(null);
            setLoginFeedback({
              providerId,
              tone: 'neutral',
              message: '登录已完成，正在同步状态。',
            });
            pushToast('服务登录成功', 'accent');
            void syncProviderAfterLogin(providerId, isSameSession);
            return;
          }

          if (outcome === 'mismatch') {
            loginSeqRef.current += 1;
            setLoginSession(null);
            setLoginFeedback({
              providerId,
              tone: 'danger',
              message: MISMATCH_EXPLANATION,
            });
            pushToast('扫码账号与原绑定账号不一致，请改用原账号', 'danger');
            return;
          }

          if (outcome === 'expired') {
            loginSeqRef.current += 1;
            setLoginSession(null);
            setLoginFeedback({
              providerId,
              tone: 'gold',
              message: EXPIRED_EXPLANATION,
            });
            return;
          }

          if (outcome === 'cancelled' || outcome === 'failed' || outcome === 'unknown') {
            loginSeqRef.current += 1;
            setLoginSession(null);
            setLoginFeedback({
              providerId,
              tone: 'danger',
              message:
                outcome === 'cancelled'
                  ? '扫码已在客户端取消，本次登录已终止。'
                  : '扫码登录未完成，已停止检查，请重新点击「扫码登录」。',
            });
            return;
          }

          const nextDeadline =
            typeof res.expires_in === 'number' && Number.isFinite(res.expires_in) && res.expires_in > 0
              ? Math.min(expiresAt, Date.now() + clampLoginTtlSec(res.expires_in) * 1000)
              : expiresAt;

          if (Date.now() >= nextDeadline) {
            loginSeqRef.current += 1;
            setLoginSession(null);
            setLoginFeedback({
              providerId,
              tone: 'gold',
              message: EXPIRED_EXPLANATION,
            });
            return;
          }

          setLoginSession((prev) => {
            if (!prev || prev.loginId !== loginId || prev.providerId !== providerId) return prev;
            return {
              ...prev,
              expiresAt: nextDeadline,
              statusText:
                outcome === 'scanned'
                  ? '已扫码，请在客户端确认授权'
                  : '请使用对应客户端扫描二维码',
            };
          });

          scheduleNextPoll(providerId, loginId, nextDeadline, seq, isSameSession);
        } catch {
          pollInFlightRef.current = false;
          if (!mountedRef.current || seq !== loginSeqRef.current) return;
          if (!isSameSession() || bossModeRef.current || document.hidden) {
            clearTransientState(true);
            return;
          }
          // Strictly no background retry on failure; clear QR and wait for manual retry.
          loginSeqRef.current += 1;
          setLoginSession(null);
          setLoginFeedback({
            providerId,
            tone: 'danger',
            message: '检查扫码状态失败，已停止自动检查并清除二维码，请手动重新扫码。',
          });
          pushToast('扫码状态检查中断，已停止轮询', 'danger');
        }
      }, POLL_INTERVAL_MS);
    },
    [stopPolling, clearTransientState, pushToast, syncProviderAfterLogin],
  );

  const handleRefreshProvider = useCallback(
    async (provider: DownloadProvider) => {
      if (disabled || isBossMode || actionLockRef.current) return;
      const isSameSession = captureSession();
      const displayName = formatProviderName(provider);
      const isExternal = provider.authorization === 'external';
      const wasWaitingLogin = provider.state.trim().toLowerCase() === 'waiting_login';

      actionLockRef.current = true;
      setBusyAction({ kind: 'refresh', providerId: provider.id });
      setLoginFeedback((prev) => (prev?.providerId === provider.id ? null : prev));

      try {
        const updated = await refreshDownloadProvider(provider.id);
        if (!mountedRef.current || !isSameSession()) return;
        onProviderUpdated(updated);

        const nextState = updated.state.trim().toLowerCase();
        if (isExternal && nextState === 'waiting_login') {
          setCheckedExternalIds((prev) =>
            prev.includes(provider.id) ? prev : [...prev, provider.id],
          );
          pushToast('尚未检测到外部登录，请确认外部授权后再检查', 'info');
        } else if (isExternal && wasWaitingLogin && nextState !== 'unavailable') {
          setCheckedExternalIds((prev) => prev.filter((id) => id !== provider.id));
          const needsFolder =
            nextState === 'waiting_destination' ||
            updated.destinations.some((d) => !d.name?.trim());
          if (nextState !== 'waiting_destination') {
            setLoginFeedback({
              providerId: provider.id,
              tone: needsFolder ? 'gold' : 'neutral',
              message: needsFolder
                ? '已确认连接，请在下方选择保存目录。'
                : '已确认连接，当前服务已就绪。',
            });
          }
          pushToast(
            needsFolder ? '已确认连接，请选择保存目录' : `${displayName} 已确认连接`,
            'accent',
          );
        } else {
          if (isExternal) {
            setCheckedExternalIds((prev) => prev.filter((id) => id !== provider.id));
          }
          pushToast(`${displayName} 状态已更新`, 'info');
        }
      } catch {
        if (!mountedRef.current || !isSameSession()) return;
        if (isExternal) {
          setLoginFeedback({
            providerId: provider.id,
            tone: 'danger',
            message:
              '暂时未能确认连接状态，请确认外部服务正在运行且网络可达后，再点击「检查连接」重试。',
          });
          pushToast('检查连接失败，请确认外部服务可用后重试', 'danger');
        } else {
          pushToast(`刷新 ${displayName} 状态失败，请稍后重试`, 'danger');
        }
      } finally {
        actionLockRef.current = false;
        if (mountedRef.current) {
          setBusyAction(null);
        }
      }
    },
    [disabled, isBossMode, captureSession, onProviderUpdated, pushToast],
  );

  const handleStartLogin = useCallback(
    async (provider: DownloadProvider) => {
      if (disabled || isBossMode || actionLockRef.current) return;
      if (provider.authorization === 'external' || provider.authorization === 'account') return;
      if (provider.state.trim().toLowerCase() === 'unavailable') return;
      const isSameSession = captureSession();
      const displayName = formatProviderName(provider);

      stopPolling();
      const seq = ++loginSeqRef.current;
      setLoginSession(null);
      setLoginFeedback(null);

      actionLockRef.current = true;
      setBusyAction({ kind: 'login', providerId: provider.id });

      try {
        const res = await startLogin(provider.id);
        if (!mountedRef.current || seq !== loginSeqRef.current) return;
        if (!isSameSession() || bossModeRef.current || document.hidden) {
          clearTransientState(true);
          return;
        }

        const outcome = classifyLoginStatus(res);
        if (outcome === 'mismatch') {
          setLoginFeedback({
            providerId: provider.id,
            tone: 'danger',
            message: MISMATCH_EXPLANATION,
          });
          pushToast('扫码账号与原绑定账号不一致，请改用原账号', 'danger');
          return;
        }

        if (outcome === 'expired') {
          setLoginFeedback({
            providerId: provider.id,
            tone: 'gold',
            message: EXPIRED_EXPLANATION,
          });
          return;
        }

        if (outcome === 'success') {
          setLoginFeedback({
            providerId: provider.id,
            tone: 'neutral',
            message: '当前服务已处于登录状态。',
          });
          pushToast(`${displayName} 已登录`, 'accent');
          try {
            const updated = await refreshDownloadProvider(provider.id);
            if (mountedRef.current && isSameSession() && !bossModeRef.current) {
              onProviderUpdated(updated);
            }
          } catch {
            // Login is already valid; user can manually refresh status if needed.
          }
          return;
        }

        if (outcome === 'failed' || outcome === 'cancelled') {
          setLoginFeedback({
            providerId: provider.id,
            tone: 'danger',
            message: '当前无法发起扫码登录，请稍后手动重试。',
          });
          pushToast('发起扫码登录未成功', 'danger');
          return;
        }

        const safeQr = getSafeQrDataUrl(res.qr_data_url);
        const loginId = typeof res.login_id === 'string' ? res.login_id.trim() : '';

        if (!safeQr || !loginId) {
          setLoginFeedback({
            providerId: provider.id,
            tone: 'danger',
            message: '未收到有效的二维码图片，已取消本次登录。',
          });
          pushToast('二维码格式无效，已拦截显示', 'danger');
          return;
        }

        const ttlSec = clampLoginTtlSec(res.expires_in);
        const expiresAt = Date.now() + ttlSec * 1000;
        setNowMs(Date.now());
        setLoginSession({
          providerId: provider.id,
          providerName: displayName,
          loginId,
          qrDataUrl: safeQr,
          expiresAt,
          statusText: '请使用对应客户端扫描二维码',
        });

        scheduleNextPoll(provider.id, loginId, expiresAt, seq, isSameSession);
      } catch {
        if (!mountedRef.current || seq !== loginSeqRef.current || !isSameSession()) return;
        setLoginFeedback({
          providerId: provider.id,
          tone: 'danger',
          message: `发起 ${displayName} 扫码登录失败，请稍后重试。`,
        });
        pushToast(`发起 ${displayName} 扫码登录失败`, 'danger');
      } finally {
        actionLockRef.current = false;
        if (mountedRef.current) {
          setBusyAction(null);
        }
      }
    },
    [
      disabled,
      isBossMode,
      captureSession,
      stopPolling,
      clearTransientState,
      pushToast,
      onProviderUpdated,
      scheduleNextPoll,
    ],
  );

  const handleCloseQr = useCallback(() => {
    stopPolling();
    loginSeqRef.current += 1;
    setLoginSession(null);
  }, [stopPolling]);

  const loadFoldersForLevel = useCallback(
    async (providerId: string, parentId: string, nextStack: Destination[]) => {
      const isSameSession = captureSession();
      const seq = ++folderSeqRef.current;

      setFolderDialog((prev) => {
        if (!prev || prev.providerId !== providerId) return prev;
        return {
          ...prev,
          stack: nextStack,
          items: [],
          selectedFolder: null,
          loading: true,
          error: null,
        };
      });

      try {
        const res = await listDownloadFolders(providerId, parentId);
        if (!mountedRef.current || seq !== folderSeqRef.current) return;
        if (!isSameSession() || bossModeRef.current || document.hidden) {
          clearTransientState(true);
          return;
        }
        const items = Array.isArray(res.items) ? res.items : [];
        setFolderDialog((prev) => {
          if (!prev || prev.providerId !== providerId) return prev;
          return {
            ...prev,
            stack: nextStack,
            items,
            loading: false,
            error: null,
          };
        });
      } catch {
        if (!mountedRef.current || seq !== folderSeqRef.current || !isSameSession()) return;
        setFolderDialog((prev) => {
          if (!prev || prev.providerId !== providerId) return prev;
          return {
            ...prev,
            loading: false,
            error: '读取目录列表失败，请确认服务已登录后重试。',
          };
        });
      }
    },
    [captureSession, clearTransientState],
  );

  const handleOpenFolderDialog = useCallback(
    (provider: DownloadProvider, dest: DownloadProvider['destinations'][number]) => {
      if (disabled || isBossMode || actionLockRef.current || dest.custom) return;
      if (provider.state.trim().toLowerCase() === 'unavailable') return;
      const waitingCount =
        typeof dest.waiting_count === 'number' &&
        Number.isFinite(dest.waiting_count) &&
        dest.waiting_count > 0
          ? Math.floor(dest.waiting_count)
          : 0;
      folderSeqRef.current += 1;
      setFolderDialog({
        providerId: provider.id,
        providerName: formatProviderName(provider),
        destKey: dest.key,
        destLabel: dest.label || '保存目录',
        currentBoundName: dest.name,
        waitingCount,
        waitingRevision: dest.waiting_revision,
        stack: [],
        items: [],
        selectedFolder: null,
        loading: true,
        saving: false,
        error: null,
      });
      void loadFoldersForLevel(provider.id, '', []);
    },
    [disabled, isBossMode, loadFoldersForLevel],
  );

  const handleDestinationsChanged = useCallback(
    (providerId: string, destinations: DownloadProvider['destinations']) => {
      const target = providers.find((p) => p.id === providerId);
      if (!target) return;
      onProviderUpdated({ ...target, destinations });
    },
    [providers, onProviderUpdated],
  );

  const handleCloseFolderDialog = useCallback(() => {
    if (folderDialog?.saving) return;
    folderSeqRef.current += 1;
    setFolderDialog(null);
  }, [folderDialog]);

  const handleConfirmDestination = useCallback(async () => {
    if (!folderDialog || !folderDialog.selectedFolder || folderDialog.error) return;
    if (disabled || isBossMode || actionLockRef.current || folderDialog.saving) return;

    const targetFolder = folderDialog.selectedFolder;
    if (!targetFolder.id.trim()) return;

    const isSameSession = captureSession();
    const seq = ++folderSeqRef.current;
    const { providerId, destKey, waitingRevision } = folderDialog;

    actionLockRef.current = true;
    setBusyAction({ kind: 'destination', providerId, destKey });
    setFolderDialog((prev) => (prev ? { ...prev, saving: true, error: null } : prev));

    try {
      const updated = await setDestination(providerId, destKey, targetFolder, waitingRevision);
      if (!mountedRef.current || seq !== folderSeqRef.current) return;
      if (!isSameSession() || bossModeRef.current || document.hidden) {
        clearTransientState(true);
        return;
      }
      onProviderUpdated(updated);
      setFolderDialog(null);
      pushToast('默认保存目录已更新', 'accent');
    } catch (err) {
      if (!mountedRef.current || seq !== folderSeqRef.current || !isSameSession()) return;
      const errMsg = isConflictError(err)
        ? '等待该目录的任务已变化，请关闭后刷新列表再重新选择。'
        : '保存默认目录失败，请关闭后刷新列表再重新选择。';
      setFolderDialog((prev) =>
        prev ? { ...prev, saving: false, error: errMsg } : prev,
      );
      pushToast(errMsg, 'danger');
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) {
        setBusyAction(null);
      }
    }
  }, [
    folderDialog,
    disabled,
    isBossMode,
    captureSession,
    clearTransientState,
    onProviderUpdated,
    pushToast,
  ]);

  if (providers.length === 0) return null;

  const remainingSec = loginSession
    ? Math.max(0, Math.ceil((loginSession.expiresAt - nowMs) / 1000))
    : 0;
  const currentParentFolder =
    folderDialog && folderDialog.stack.length > 0
      ? folderDialog.stack[folderDialog.stack.length - 1]
      : null;

  return (
    <div className="space-y-3">
      <p className="text-xs text-[var(--text-dim)]">
        这里接收新下载任务。把已有网盘文件存到 NAS 或电脑，请用本地保存。
      </p>

      {providers.map((provider) => {
        const displayName = formatProviderName(provider);
        const external = provider.authorization === 'external';
        const accountAuth = provider.authorization === 'account';
        const externalWaiting = external && provider.state === 'waiting_login';
        const accountWaiting = accountAuth && provider.state === 'waiting_login';
        const externalChecked =
          provider.connection_checked === true ||
          (provider.connection_checked === undefined &&
            checkedExternalIds.includes(provider.id));
        const stateMeta = externalWaiting
          ? {
              ...formatProviderState(provider.state),
              label: externalChecked ? '待授权' : '待检查连接',
              hint: externalChecked
                ? '尚未检测到外部服务登录状态。请检查外部服务是否已完成授权，完成后返回再点击「检查连接」。'
                : '如果已在外部服务登录，先检查连接。连接后在这里选保存目录。',
            }
          : accountWaiting
            ? {
                ...formatProviderState(provider.state),
                label: '待连接账号',
                hint: provider.account_setup
                  ? '请点击「连接账号」按提示验证本人服务信息，连接后在这里选保存目录。'
                  : '当前服务尚未下发账号连接配置。',
              }
            : formatProviderState(provider.state);
        const isRefreshing =
          busyAction?.kind === 'refresh' && busyAction.providerId === provider.id;
        const isStartingLogin =
          busyAction?.kind === 'login' && busyAction.providerId === provider.id;
        const isAnyBusy = busyAction !== null || disabled || isBossMode;
        const activeQr =
          !external && !accountAuth && !isBossMode && loginSession && loginSession.providerId === provider.id
            ? loginSession
            : null;
        const feedback =
          !isBossMode && loginFeedback && loginFeedback.providerId === provider.id
            ? loginFeedback
            : null;

        const quotaLeft =
          typeof provider.quota_left === 'number' && Number.isFinite(provider.quota_left)
            ? provider.quota_left
            : null;
        const quotaTotal =
          typeof provider.quota_total === 'number' &&
          Number.isFinite(provider.quota_total) &&
          provider.quota_total > 0
            ? provider.quota_total
            : null;
        const quotaRatio =
          quotaLeft !== null && quotaTotal !== null
            ? Math.max(0, Math.min(100, Math.round((quotaLeft / quotaTotal) * 100)))
            : null;

        return (
          <div
            key={provider.id}
            ref={(el) => {
              if (el) providerCardRefs.current.set(provider.id, el);
              else providerCardRefs.current.delete(provider.id);
            }}
            style={{ scrollMarginTop: '5rem' }}
            className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3.5 space-y-3"
          >
            <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-semibold text-[var(--ink)] break-words">
                    {displayName}
                  </h3>
                  <span
                    className="inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium"
                    style={
                      stateMeta.tone === 'danger'
                        ? {
                            color: 'var(--danger)',
                            borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                            backgroundColor: 'color-mix(in srgb, var(--danger) 12%, transparent)',
                          }
                        : stateMeta.tone === 'gold'
                          ? {
                              color: 'var(--gold)',
                              borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                              backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                            }
                          : {
                              color: 'var(--text-primary)',
                              borderColor: 'var(--stroke)',
                              backgroundColor: 'var(--card)',
                            }
                    }
                  >
                    {stateMeta.label}
                  </span>
                </div>

                <p className="text-xs text-[var(--text-dim)] break-all">
                  账号：{isBossMode ? '已隐藏' : provider.account_label?.trim() || (provider.state === 'waiting_login' || stateMeta.unavailable ? '未连接' : '已连接')}
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <button
                  type="button"
                  disabled={isAnyBusy}
                  onClick={() => void handleRefreshProvider(provider)}
                  className={
                    externalWaiting
                      ? 'inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--gold)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2'
                      : 'inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2'
                  }
                  style={
                    externalWaiting
                      ? {
                          borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                          backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                        }
                      : undefined
                  }
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
                  <span>
                    {externalWaiting
                      ? isRefreshing
                        ? '检查中'
                        : '检查连接'
                      : isRefreshing
                        ? '刷新中'
                        : '刷新状态'}
                  </span>
                </button>

                {accountAuth && provider.account_setup && !stateMeta.unavailable && (
                  <AccountConnect
                    provider={provider}
                    setup={provider.account_setup}
                    disabled={isAnyBusy}
                    onProviderUpdated={onProviderUpdated}
                  />
                )}

                {!external && !accountAuth && !stateMeta.unavailable && (
                  <button
                    type="button"
                    disabled={isAnyBusy}
                    onClick={() => void handleStartLogin(provider)}
                    className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium text-[var(--gold)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                    style={{
                      borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                      backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                    }}
                  >
                    {isStartingLogin ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <QrCode className="h-3.5 w-3.5" />
                    )}
                    <span>{isStartingLogin ? '获取中' : activeQr ? '重新扫码' : '扫码登录'}</span>
                  </button>
                )}
              </div>
            </div>

            {stateMeta.hint && (external || accountAuth || provider.state !== 'waiting_login') && (
              <p
                className="rounded-lg border px-3 py-2 text-xs"
                style={
                  stateMeta.tone === 'danger'
                    ? {
                        color: 'var(--danger)',
                        borderColor: 'color-mix(in srgb, var(--danger) 35%, transparent)',
                        backgroundColor: 'color-mix(in srgb, var(--danger) 8%, transparent)',
                      }
                    : {
                        color: 'var(--gold)',
                        borderColor: 'color-mix(in srgb, var(--gold) 35%, transparent)',
                        backgroundColor: 'color-mix(in srgb, var(--gold) 8%, transparent)',
                      }
                }
              >
                {stateMeta.hint}
              </p>
            )}

            {(quotaLeft !== null || provider.free_bytes != null) && <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div className="rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-2">
                <div className="flex items-center justify-between gap-2 text-xs">
                  <span className="text-[var(--text-dim)]">可用配额</span>
                  <span className="font-medium text-[var(--text-primary)]">
                    {quotaLeft !== null && quotaTotal !== null
                      ? `${quotaLeft} / ${quotaTotal}`
                      : quotaLeft !== null
                        ? `${quotaLeft}`
                        : '未提供'}
                  </span>
                </div>
                {quotaRatio !== null && (
                  <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--soft)]">
                    <div
                      className="h-full rounded-full transition-all"
                      style={{
                        width: `${quotaRatio}%`,
                        backgroundColor: quotaRatio <= 15 ? 'var(--danger)' : 'var(--gold)',
                      }}
                    />
                  </div>
                )}
              </div>

              <div className="flex items-center justify-between gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 text-xs">
                <span className="inline-flex items-center gap-1.5 text-[var(--text-dim)]">
                  <HardDrive className="h-3.5 w-3.5 shrink-0" />
                  <span>可用空间</span>
                </span>
                <span className="font-medium text-[var(--text-primary)]">
                  {formatBytes(provider.free_bytes)}
                </span>
              </div>
            </div>}

            {feedback && (
              <div
                role="status"
                className="flex items-start justify-between gap-2 rounded-lg border px-3 py-2 text-xs"
                style={
                  feedback.tone === 'danger'
                    ? {
                        color: 'var(--danger)',
                        borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                        backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                      }
                    : feedback.tone === 'gold'
                      ? {
                          color: 'var(--gold)',
                          borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                          backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                        }
                      : {
                          color: 'var(--text-primary)',
                          borderColor: 'var(--stroke)',
                          backgroundColor: 'var(--card)',
                        }
                }
              >
                <div className="flex items-start gap-2 min-w-0">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span className="break-words">{feedback.message}</span>
                </div>
                <button
                  type="button"
                  aria-label="关闭提示"
                  onClick={() => setLoginFeedback(null)}
                  className="shrink-0 rounded p-0.5 opacity-80 hover:opacity-100"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            {activeQr && (
              <div className="rounded-xl border border-[var(--stroke)] bg-[var(--card)] p-3.5">
                <div className="flex flex-col items-center gap-3 sm:flex-row sm:items-start">
                  <div className="shrink-0 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-2">
                    <img
                      src={activeQr.qrDataUrl}
                      alt={`${displayName} 登录二维码`}
                      className="h-44 w-44 max-w-full rounded-lg object-contain"
                      style={{ imageRendering: 'pixelated' }}
                    />
                  </div>

                  <div className="flex-1 min-w-0 space-y-2 text-center sm:text-left">
                    <div className="flex flex-wrap items-center justify-center gap-2 sm:justify-start">
                      <span className="text-sm font-medium text-[var(--ink)]">
                        {activeQr.statusText}
                      </span>
                      <span
                        className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs"
                        style={{
                          color: 'var(--gold)',
                          borderColor: 'color-mix(in srgb, var(--gold) 40%, transparent)',
                          backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                        }}
                      >
                        <Clock className="h-3 w-3" />
                        <span>{remainingSec} 秒</span>
                      </span>
                    </div>

                    <p className="text-xs text-[var(--text-dim)]">
                      每 3 秒检查一次，离页、隐藏、关闭或过期自动清除。
                    </p>

                    <button
                      type="button"
                      onClick={handleCloseQr}
                      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                    >
                      <X className="h-3.5 w-3.5" />
                      <span>关闭二维码</span>
                    </button>
                  </div>
                </div>
              </div>
            )}

            {(() => {
              const defaultDestinations = provider.destinations.filter((d) => !d.custom);
              const normalizedState = provider.state.trim().toLowerCase();
              const isConnected =
                normalizedState === 'ready' ||
                normalizedState === 'waiting_space' ||
                normalizedState === 'waiting_quota';
              const showPlaceRules = Boolean(provider.place_rules) && isConnected;
              const showInboxPair =
                Boolean(provider.inbox_mapping) &&
                isConnected &&
                provider.destinations.some((d) => Boolean(d.name?.trim()));

              return (
                <>
                  {defaultDestinations.length > 0 && (
                    <div className="space-y-2 border-t border-[var(--stroke)] pt-2.5">
                      <p className="text-[11px] text-[var(--text-dim)]">
                        以下设置以后的默认保存位置；只想安排某一笔任务，请在任务卡上单独选择。
                      </p>
                      {defaultDestinations.map((dest) => {
                        const hasBound = Boolean(dest.name?.trim());
                        const waitingCount =
                          typeof dest.waiting_count === 'number' &&
                          Number.isFinite(dest.waiting_count) &&
                          dest.waiting_count > 0
                            ? Math.floor(dest.waiting_count)
                            : 0;
                        const isSavingThis =
                          busyAction?.kind === 'destination' &&
                          busyAction.providerId === provider.id &&
                          busyAction.destKey === dest.key;

                        return (
                          <div
                            key={dest.key}
                            className="flex flex-col gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 sm:flex-row sm:items-center sm:justify-between"
                          >
                            <div className="min-w-0 space-y-0.5">
                              <div className="text-xs font-medium text-[var(--ink)] break-words">
                                {dest.label || '保存目录'}
                              </div>
                              {dest.description?.trim() && (
                                <p className="text-[11px] text-[var(--text-dim)] break-words">
                                  {dest.description.trim()}
                                </p>
                              )}
                              <div className="flex items-center gap-1.5 text-xs text-[var(--text-dim)]">
                                <Folder className="h-3.5 w-3.5 shrink-0" />
                                <span
                                  className="truncate"
                                  style={!hasBound && !isBossMode ? { color: 'var(--gold)' } : undefined}
                                >
                                  {isBossMode
                                    ? '已隐藏'
                                    : hasBound
                                      ? dest.name
                                      : externalWaiting
                                        ? '检查连接后选择目录'
                                        : provider.state === 'waiting_login'
                                          ? '连接账号后选择目录'
                                          : '未选目录'}
                                </span>
                              </div>
                              {waitingCount > 0 && !isBossMode && (
                                <p className="text-[11px] text-[var(--gold)] break-words">
                                  还有 {waitingCount} 笔已确认的任务在等这个目录
                                </p>
                              )}
                            </div>

                            {!stateMeta.unavailable && (
                              <button
                                type="button"
                                disabled={isAnyBusy || provider.state === 'waiting_login'}
                                onClick={() => handleOpenFolderDialog(provider, dest)}
                                className="inline-flex min-h-[34px] shrink-0 items-center justify-center gap-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2"
                              >
                                <FolderOpen className="h-3.5 w-3.5" />
                                <span>
                                  {isSavingThis ? '保存中' : hasBound ? '更改目录' : '选择目录'}
                                </span>
                              </button>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {showPlaceRules && (
                    <FolderRules
                      provider={provider}
                      disabled={isAnyBusy}
                      onDestinationsChanged={handleDestinationsChanged}
                    />
                  )}

                  {showInboxPair && (
                    <InboxPair
                      provider={provider}
                      disabled={isAnyBusy}
                    />
                  )}
                </>
              );
            })()}
          </div>
        );
      })}

      {folderDialog && !isBossMode && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4">
          <div
            aria-hidden="true"
            onClick={handleCloseFolderDialog}
            className="fixed inset-0 bg-[var(--bg-root)] opacity-80"
          />

          <dialog
            open
            aria-modal="true"
            aria-labelledby="downloads-folder-dialog-title"
            className="relative z-10 m-0 flex max-h-[85vh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-0 text-[var(--text-primary)] shadow-2xl"
          >
            <div className="flex items-start justify-between gap-3 border-b border-[var(--stroke)] px-4 py-3.5">
              <div className="min-w-0">
                <h3
                  id="downloads-folder-dialog-title"
                  className="text-sm font-semibold text-[var(--ink)] break-words"
                >
                  选择文件夹 · {folderDialog.providerName}
                </h3>
                <p className="mt-0.5 text-xs text-[var(--text-dim)] break-words">
                  {folderDialog.destLabel}
                  {folderDialog.currentBoundName ? `（当前：${folderDialog.currentBoundName}）` : ''}
                </p>
              </div>
              <button
                type="button"
                disabled={folderDialog.saving}
                aria-label="关闭目录选择"
                onClick={handleCloseFolderDialog}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-[var(--text-dim)] disabled:opacity-50"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="border-b border-[var(--stroke)] bg-[var(--soft)] px-4 py-2.5 space-y-2">
              <div className="flex flex-wrap items-center gap-1 text-xs">
                <button
                  type="button"
                  disabled={folderDialog.loading || folderDialog.saving}
                  onClick={() => void loadFoldersForLevel(folderDialog.providerId, '', [])}
                  className="rounded px-1.5 py-0.5 font-medium text-[var(--text-primary)] hover:underline disabled:opacity-50"
                >
                  全部目录
                </button>
                {folderDialog.stack.map((crumb, idx) => (
                  <span key={crumb.id} className="inline-flex items-center gap-1 min-w-0">
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--text-dim)]" />
                    <button
                      type="button"
                      disabled={folderDialog.loading || folderDialog.saving}
                      onClick={() => {
                        const targetStack = folderDialog.stack.slice(0, idx + 1);
                        void loadFoldersForLevel(folderDialog.providerId, crumb.id, targetStack);
                      }}
                      className="max-w-[140px] truncate rounded px-1.5 py-0.5 font-medium text-[var(--text-primary)] hover:underline disabled:opacity-50"
                    >
                      {crumb.name}
                    </button>
                  </span>
                ))}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {folderDialog.stack.length > 0 && (
                  <button
                    type="button"
                    disabled={folderDialog.loading || folderDialog.saving}
                    onClick={() => {
                      const nextStack = folderDialog.stack.slice(0, -1);
                      const parentId =
                        nextStack.length > 0 ? nextStack[nextStack.length - 1].id : '';
                      void loadFoldersForLevel(folderDialog.providerId, parentId, nextStack);
                    }}
                    className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    <span>上一级</span>
                  </button>
                )}

                <button
                  type="button"
                  disabled={folderDialog.loading || folderDialog.saving}
                  onClick={() => {
                    const parentId = currentParentFolder ? currentParentFolder.id : '';
                    void loadFoldersForLevel(
                      folderDialog.providerId,
                      parentId,
                      folderDialog.stack,
                    );
                  }}
                  className="inline-flex min-h-[32px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${folderDialog.loading ? 'animate-spin' : ''}`}
                  />
                  <span>刷新</span>
                </button>

                {currentParentFolder && (
                  <button
                    type="button"
                    disabled={folderDialog.saving}
                    onClick={() =>
                      setFolderDialog((prev) =>
                        prev ? { ...prev, selectedFolder: currentParentFolder } : prev,
                      )
                    }
                    className="inline-flex min-h-[32px] max-w-full items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium disabled:opacity-50"
                    style={
                      folderDialog.selectedFolder?.id === currentParentFolder.id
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
                    <span className="truncate">选择当前：{currentParentFolder.name}</span>
                  </button>
                )}
              </div>
            </div>

            <div className="flex-1 overflow-y-auto px-4 py-3">
              {folderDialog.error && (
                <div
                  className="mb-3 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs"
                  style={{
                    color: 'var(--danger)',
                    borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                  }}
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span className="break-words">{folderDialog.error}</span>
                </div>
              )}

              {folderDialog.loading ? (
                <div className="flex items-center justify-center gap-2 py-10 text-xs text-[var(--text-dim)]">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span>正在读取目录...</span>
                </div>
              ) : folderDialog.error ? null : folderDialog.items.length === 0 ? (
                <div className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-8 text-center text-xs text-[var(--text-dim)]">
                  <p>当前层级下没有子文件夹。</p>
                  {currentParentFolder && (
                    <p className="mt-1">可点选上方「选择当前：{currentParentFolder.name}」。</p>
                  )}
                </div>
              ) : (
                <ul className="space-y-1.5">
                  {folderDialog.items.map((folder) => {
                    const isSelected = folderDialog.selectedFolder?.id === folder.id;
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
                          disabled={folderDialog.saving}
                          onClick={() =>
                            setFolderDialog((prev) =>
                              prev ? { ...prev, selectedFolder: folder } : prev,
                            )
                          }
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
                          disabled={folderDialog.saving}
                          onClick={() =>
                            void loadFoldersForLevel(folderDialog.providerId, folder.id, [
                              ...folderDialog.stack,
                              folder,
                            ])
                          }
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

            <div className="border-t border-[var(--stroke)] bg-[var(--soft)] px-4 py-3 space-y-2.5">
              <div className="space-y-1 text-xs text-[var(--text-dim)]">
                <div className="truncate">
                  {folderDialog.selectedFolder ? (
                    <span>
                      已点选：
                      <strong className="font-medium text-[var(--ink)]">
                        {folderDialog.selectedFolder.name}
                      </strong>
                    </span>
                  ) : (
                    <span>请明确点选一个具体文件夹（不会自动默认根目录）</span>
                  )}
                </div>
                <p className="text-[11px] text-[var(--text-dim)]">
                  确认后将更新此位置以后的默认保存目录。
                </p>
              </div>

              {folderDialog.waitingCount > 0 && (
                <div
                  className="rounded-lg border px-3 py-2 text-xs leading-relaxed break-words"
                  style={{
                    color: 'var(--gold)',
                    borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                  }}
                >
                  还有 {folderDialog.waitingCount} 笔已确认的任务在等这个目录，设置后会一并按原条件继续。只想安排一笔，请在任务卡上选。
                </div>
              )}

              <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
                <button
                  type="button"
                  disabled={folderDialog.saving}
                  onClick={handleCloseFolderDialog}
                  className="inline-flex min-h-[38px] items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-4 py-2 text-xs font-medium text-[var(--text-primary)] disabled:opacity-50"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={
                    !folderDialog.selectedFolder ||
                    Boolean(folderDialog.error) ||
                    folderDialog.loading ||
                    folderDialog.saving
                  }
                  onClick={() => void handleConfirmDestination()}
                  className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-4 py-2 text-xs font-semibold text-[var(--bg-root)] transition-opacity disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {folderDialog.saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  <span>{folderDialog.saving ? '保存中...' : '确认默认目录'}</span>
                </button>
              </div>
            </div>
          </dialog>
        </div>
      )}
    </div>
  );
}
