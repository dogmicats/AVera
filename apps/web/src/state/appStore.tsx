import { clearClientDiagnostics } from '@/state/diagnosticsBuffer';
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { applyThemeToDom, DEFAULT_THEME_KEY, getPaletteByKey, type ThemePalette } from '@/design/palettes';
import { DEFAULT_SHORTCUTS } from '@/design/shortcuts';
import { isTauriRuntime, transport, TransportError, type TransportConfig } from '@/adapters/transport';
import { desktopBridge, type NativeMpvInfo } from '@/adapters/desktop';
import { refreshNativeMpvInfo } from '@/adapters/player';
import { DEFAULT_CARD_TITLE_FIELDS } from '@/components/media/MarkBadges';
import { fetchUserPreferences, updateUserPreferences } from '@/api/averaV1';
import { fetchClientConfig } from '@/api/client';
import type {
  AuthUser,
  CardTitleField,
  CloudUserPreferences,
  LightboxImage,
  LocalUserPrefs,
  MediaItem,
  MiniPlayerState,
  SavedView,
  ServerCapabilities,
} from '@/types/amane';

// Same-origin browser tabs use the same login, but their picks remain private
// to each tab. Signal only the end of that login, never an identity or token.
const END_LOGIN = 'avera.web.end-login';
function sharedBrowserLogin() {
  return !isTauriRuntime() && transport.getConfig().mode === 'proxy';
}

// A reload can cancel the POST while the browser still holds an HttpOnly
// cookie. Only an explicit new login may resume automatic account restore.
function browserSignedOut(set?: boolean) {
  if (!sharedBrowserLogin()) return false;
  const key = 'avera.web.signed-out:' + window.location.pathname.replace(/\/+$/, '');
  for (const bin of ['localStorage', 'sessionStorage'] as const) {
    try {
      const storage = window[bin];
      if (set === undefined) {
        if (storage.getItem(key) === '1') return true;
      } else if (set) {
        storage.setItem(key, '1');
        return true;
      } else {
        storage.removeItem(key);
      }
    } catch { /* Private WebViews may limit storage to one tab. */ }
  }
  return false;
}

const THEME_STORAGE_KEY = 'avera.web.theme';
const SAVED_VIEWS_KEY = 'avera.web.savedViews.v1';
const RAIL_COLLAPSED_KEY = 'avera.web.railCollapsed';
const USER_PREFS_KEY = 'avera.web.prefs.v1';
const CARD_TITLE_FIELDS_KEY = 'avera.web.cardTitleFields.v1';

export function getAccountSessionKey(me: AuthUser, cfg: TransportConfig): string {
  const scope = typeof me.local_scope === 'string' ? me.local_scope.trim() : '';
  if (scope) return `scope:${scope}`;
  const base = cfg.serverId || cfg.serverBase;
  const uid = me.id ?? me.user_id ?? '';
  const libs = Array.isArray(me.allowed_library_ids) ? [...me.allowed_library_ids].sort().join(',') : '*';
  return `user:${base}|${uid}|${me.username}|${me.role}|${libs}`;
}

const DEFAULT_PREFS: LocalUserPrefs = {
  ambientGlow: true,
  hoverScrub: true,
  defaultExternalPlayer: 'mpv',
  seekStep: 10,
  subStyle: {
    fontSize: 20,
    bgOpacity: 0,
    bottomOffset: 10,
    color: '#FFFFFF',
  },
  shortcuts: { ...DEFAULT_SHORTCUTS },
};

export interface ToastItem {
  id: number;
  text: string;
  tone?: 'info' | 'accent' | 'danger';
  action?: { label: string; run: () => void };
}

interface AppContextValue {
  themeKey: string;
  palette: ThemePalette;
  setThemeKey: (key: string, syncCloud?: boolean) => void;

  prefs: LocalUserPrefs;
  updatePrefs: (patch: Partial<LocalUserPrefs>) => void;

  cloudPrefs: CloudUserPreferences;
  cardTitleFields: CardTitleField[];
  updateCloudPrefs: (patch: Partial<CloudUserPreferences>) => Promise<void>;

  transportCfg: TransportConfig;
  authUser: AuthUser | null;
  setupRequired: boolean;
  connected: boolean;
  connecting: boolean;
  connectionError: string;
  capabilities: ServerCapabilities | null;
  mpvInfo: NativeMpvInfo | null;
  connectServer: (cfg?: Partial<TransportConfig>) => Promise<boolean>;
  refreshAuthMe: () => Promise<AuthUser | null>;
  refreshPluginActions: () => Promise<void>;
  loginWithPassword: (username: string, password: string) => Promise<boolean>;
  setupInitialAdmin: (username: string, password: string) => Promise<boolean>;
  completeQrLogin: (bearerToken?: string) => Promise<boolean>;
  logoutSession: () => Promise<void>;
  enterDemoMode: () => void;
  openConnectModal: () => void;
  closeConnectModal: () => void;
  connectModalOpen: boolean;

  railCollapsed: boolean;
  setRailCollapsed: React.Dispatch<React.SetStateAction<boolean>>;
  toggleRail: () => void;

  savedViews: SavedView[];
  addSavedView: (view: Omit<SavedView, 'id'>) => void;
  removeSavedView: (id: string) => void;


  quickLookItem: MediaItem | null;
  quickLookList: MediaItem[];
  openQuickLook: (item: MediaItem, list?: MediaItem[]) => void;
  closeQuickLook: () => void;
  stepQuickLook: (delta: number) => void;

  lightbox: { images: LightboxImage[]; index: number } | null;
  openLightbox: (images: LightboxImage[], index?: number) => void;
  closeLightbox: () => void;
  stepLightbox: (delta: number) => void;

  miniPlayer: MiniPlayerState | null;
  setMiniPlayer: React.Dispatch<React.SetStateAction<MiniPlayerState | null>>;

  tagModalItem: MediaItem | null;
  openTagModal: (item: MediaItem) => void;
  closeTagModal: () => void;

  shortcutsOpen: boolean;
  setShortcutsOpen: React.Dispatch<React.SetStateAction<boolean>>;

  bossMode: boolean;
  toggleBossMode: () => void;

  hoveredItem: MediaItem | null;
  hoveredList: MediaItem[];
  setHoverContext: (item: MediaItem | null, list?: MediaItem[]) => void;

  toasts: ToastItem[];
  pushToast: (text: string, tone?: ToastItem['tone'], action?: ToastItem['action']) => void;
  captureSession: () => () => boolean;
}

const AppContext = createContext<AppContextValue | null>(null);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const qc = useQueryClient();

  const [themeKey, setThemeKeyState] = useState<string>(() => {
    try {
      return localStorage.getItem(THEME_STORAGE_KEY) || DEFAULT_THEME_KEY;
    } catch {
      return DEFAULT_THEME_KEY;
    }
  });

  const palette = useMemo(() => getPaletteByKey(themeKey), [themeKey]);

  useEffect(() => {
    applyThemeToDom(themeKey);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, themeKey);
    } catch {
      // ignore
    }
  }, [themeKey]);

  const [cloudPrefs, setCloudPrefs] = useState<CloudUserPreferences>(() => {
    let savedFields = DEFAULT_CARD_TITLE_FIELDS;
    try {
      const raw = localStorage.getItem(CARD_TITLE_FIELDS_KEY);
      if (raw) {
        const arr = JSON.parse(raw) as CardTitleField[];
        if (Array.isArray(arr) && arr.length > 0) savedFields = arr;
      }
    } catch {
      // ignore
    }
    return {
      theme_key: themeKey,
      card_title_fields: savedFields,
      grid_columns: 4,
      still_columns: 3,
    };
  });

  const [prefs, setPrefs] = useState<LocalUserPrefs>(() => {
    try {
      const raw = localStorage.getItem(USER_PREFS_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as Partial<LocalUserPrefs>;
        const parsedSub: Partial<LocalUserPrefs['subStyle']> = parsed.subStyle || {};
        // Smoothly upgrade the legacy default 0.55 black tape to cinema stroke (0) if untouched.
        const migratedBgOpacity =
          typeof parsedSub.bgOpacity === 'number' && Math.abs(parsedSub.bgOpacity - 0.55) < 0.005
            ? 0
            : parsedSub.bgOpacity;
        return {
          ...DEFAULT_PREFS,
          ...parsed,
          subStyle: {
            ...DEFAULT_PREFS.subStyle,
            ...parsedSub,
            ...(migratedBgOpacity !== undefined ? { bgOpacity: migratedBgOpacity } : {}),
          },
          shortcuts: { ...DEFAULT_SHORTCUTS, ...(parsed.shortcuts || {}) },
        };
      }
    } catch {
      // ignore
    }
    return DEFAULT_PREFS;
  });

  const updatePrefs = useCallback((patch: Partial<LocalUserPrefs>) => {
    setPrefs((prev) => {
      const next: LocalUserPrefs = {
        ...prev,
        ...patch,
        subStyle: patch.subStyle ? { ...prev.subStyle, ...patch.subStyle } : prev.subStyle,
        shortcuts: patch.shortcuts ? { ...prev.shortcuts, ...patch.shortcuts } : prev.shortcuts,
      };
      try {
        localStorage.setItem(USER_PREFS_KEY, JSON.stringify(next));
      } catch {
        // ignore
      }
      return next;
    });
  }, []);

  const [transportCfg, setTransportCfg] = useState<TransportConfig>(() => transport.getConfig());
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [setupRequired, setSetupRequired] = useState(false);
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(true);
  const [connectionError, setConnectionError] = useState('');
  const [capabilities, setCapabilities] = useState<ServerCapabilities | null>(null);
  const [mpvInfo, setMpvInfo] = useState<NativeMpvInfo | null>(null);
  const [connectModalOpen, setConnectModalOpen] = useState(false);

  const [railCollapsed, setRailCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem(RAIL_COLLAPSED_KEY) === '1';
    } catch {
      return false;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem(RAIL_COLLAPSED_KEY, railCollapsed ? '1' : '0');
    } catch {
      // ignore
    }
  }, [railCollapsed]);

  const [allSavedViews, setSavedViews] = useState<SavedView[]>(() => {
    try {
      const raw = localStorage.getItem(SAVED_VIEWS_KEY);
      if (raw) return JSON.parse(raw) as SavedView[];
    } catch {
      // ignore
    }
    return [
      {
        id: 'preset-high-sub',
        name: '高分中字精选',
        libraryIds: [],
        sort: 'score',
        order: 'desc',
        marks: ['中字'],
        minRating: 0,
        colorMood: '',
        q: '',
      },
      {
        id: 'preset-5star',
        name: '我的五星殿堂',
        libraryIds: [],
        sort: 'recent',
        order: 'desc',
        marks: [],
        minRating: 5,
        colorMood: '',
        q: '',
      },
    ];
  });

  useEffect(() => {
    try {
      localStorage.setItem(SAVED_VIEWS_KEY, JSON.stringify(allSavedViews));
    } catch {
      // ignore
    }
  }, [allSavedViews]);

  // Old unscoped presets remain available on this device. New filters can
  // contain private list and tag references and belong to one signed-in user.
  const viewScope = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const savedViews = useMemo(() => allSavedViews.filter(
    (view) => !view.ownerScope || view.ownerScope === viewScope,
  ), [allSavedViews, viewScope]);

  const [quickLookItem, setQuickLookItem] = useState<MediaItem | null>(null);
  const [quickLookList, setQuickLookList] = useState<MediaItem[]>([]);
  const [lightbox, setLightbox] = useState<{ images: LightboxImage[]; index: number } | null>(null);
  const [miniPlayer, setMiniPlayer] = useState<MiniPlayerState | null>(null);
  const [tagModalItem, setTagModalItem] = useState<MediaItem | null>(null);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [bossMode, setBossMode] = useState(false);
  useEffect(() => {
    if (bossMode) qc.removeQueries({ queryKey: ['memory-return'] });
  }, [qc, bossMode]);

  const [hoveredItem, setHoveredItem] = useState<MediaItem | null>(null);
  const [hoveredList, setHoveredList] = useState<MediaItem[]>([]);

  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const pushToast = useCallback((text: string, tone: ToastItem['tone'] = 'info', action?: ToastItem['action']) => {
    const id = Date.now() + Math.floor(Math.random() * 1000);
    const dismiss = () => setToasts((prev) => prev.filter((t) => t.id !== id));
    let active = true;
    const once = action && { label: action.label, run: () => {
      if (!active) return;
      active = false;
      dismiss();
      action.run();
    } };
    setToasts((prev) => [...prev.slice(-3), { id, text, tone, action: once }]);
    window.setTimeout(dismiss, action ? 15000 : 2800);
  }, []);

  const sessionSeqRef = useRef(0);
  const activeSessionKeyRef = useRef<string | null>(null);

  const nextSessionSeq = useCallback(() => {
    sessionSeqRef.current += 1;
    return sessionSeqRef.current;
  }, []);

  const isCurrentSession = useCallback((seq: number) => sessionSeqRef.current === seq, []);
  const captureSession = useCallback(() => {
    const seq = sessionSeqRef.current;
    return () => isCurrentSession(seq);
  }, [isCurrentSession]);

  const clearTransientOverlays = useCallback(() => {
    setQuickLookItem(null);
    setQuickLookList([]);
    setLightbox(null);
    setMiniPlayer(null);
    setTagModalItem(null);
    setHoveredItem(null);
    setHoveredList([]);
  }, []);

  const clearSessionCache = useCallback(
    (mode: 'wipe' | 'switch') => {
      clearClientDiagnostics();
      clearTransientOverlays();
      void qc.cancelQueries();
      if (mode === 'wipe') {
        qc.clear();
      } else {
        qc.removeQueries({ type: 'inactive' });
      }
    },
    [clearTransientOverlays, qc],
  );

  const hydrateCloudPrefs = useCallback(
    async (seq: number) => {
      if (transport.isDemoMode() || !isCurrentSession(seq)) return;
      try {
        const cp = await fetchUserPreferences();
        if (transport.isDemoMode() || !isCurrentSession(seq)) return;
        setCloudPrefs(cp);
        if (cp.card_title_fields?.length) {
          try {
            localStorage.setItem(CARD_TITLE_FIELDS_KEY, JSON.stringify(cp.card_title_fields));
          } catch {
            // ignore
          }
        }
      } catch {
        // keep local defaults
      }
    },
    [isCurrentSession],
  );

  const updateCloudPrefs = useCallback(
    async (patch: Partial<CloudUserPreferences>) => {
      const seq = sessionSeqRef.current;
      setCloudPrefs((prev) => {
        const next = { ...prev, ...patch };
        if (next.card_title_fields?.length) {
          try {
            localStorage.setItem(CARD_TITLE_FIELDS_KEY, JSON.stringify(next.card_title_fields));
          } catch {
            // ignore
          }
        }
        return next;
      });
      if (!transport.isDemoMode() && connected) {
        try {
          const saved = await updateUserPreferences(patch);
          if (!isCurrentSession(seq)) return;
          setCloudPrefs((prev) => ({ ...prev, ...saved }));
        } catch {
          if (!isCurrentSession(seq)) return;
          pushToast('云端偏好同步失败，已保留本地生效', 'danger');
        }
      }
    },
    [connected, isCurrentSession, pushToast],
  );

  const setThemeKey = useCallback(
    (key: string, syncCloud = false) => {
      setThemeKeyState(key);
      if (syncCloud) {
        void updateCloudPrefs({ theme_key: key });
      }
    },
    [updateCloudPrefs],
  );

  const connectServer = useCallback(
    async (patch: Partial<TransportConfig> = {}): Promise<boolean> => {
      const seq = nextSessionSeq();
      if (patch.serverBase && patch.serverBase !== transport.getConfig().serverBase) clearClientDiagnostics();
      const wasDemo = transport.isDemoMode();
      if (Object.keys(patch).length > 0) {
        transport.setConfig(patch);
      }
      const nextCfg = transport.getConfig();
      const isNowDemo = transport.isDemoMode();
      setTransportCfg(nextCfg);
      if (wasDemo !== isNowDemo) {
        clearSessionCache('wipe');
        activeSessionKeyRef.current = null;
        setAuthUser(null);
        setConnected(false);
      }
      setConnecting(true);
      setConnectionError('');
      try {
        if (isNowDemo) {
          const caps = await transport.fetchCapabilities();
          if (!isCurrentSession(seq)) return false;
          const nextIdentity = 'demo:preview';
          if (activeSessionKeyRef.current !== nextIdentity) {
            clearSessionCache('switch');
          }
          activeSessionKeyRef.current = nextIdentity;
          setCapabilities(caps);
          setAuthUser({
            id: 1,
            username: 'preview',
            display_name: '预览体验',
            role: 'admin',
            can_download: true,
            can_use_ai: true,
            can_cast: true,
            can_edit_meta: true,
          });
          setSetupRequired(false);
          setConnected(true);
          setConnectModalOpen(false);
          void qc.resetQueries();
          return true;
        }
        await transport.hydrateKeyring();
        if (!isCurrentSession(seq)) return false;
        await transport.probeBestRoute();
        if (!isCurrentSession(seq)) return false;
        const caps = await transport.fetchCapabilities();
        if (!isCurrentSession(seq)) return false;
        setSetupRequired(Boolean(caps.setup_required));

        if (caps.setup_required || browserSignedOut()) {
          if (activeSessionKeyRef.current !== null) {
            clearSessionCache('wipe');
            activeSessionKeyRef.current = null;
          }
          setCapabilities(caps);
          setAuthUser(null);
          setConnected(false);
          setConnectModalOpen(true);
          return false;
        }

        const me = await transport.fetchMe();
        if (!isCurrentSession(seq)) return false;
        const nextIdentity = getAccountSessionKey(me, transport.getConfig());
        const identityChanged = activeSessionKeyRef.current !== nextIdentity;
        if (identityChanged) {
          clearSessionCache('switch');
        }
        activeSessionKeyRef.current = nextIdentity;
        setAuthUser(me);
        const role = me.role === 'admin' ? 'admin' : 'viewer';
        setCapabilities({ ...caps, role });
        if (identityChanged) {
          await qc.resetQueries();
        }
        if (!isCurrentSession(seq)) return false;
        setConnected(true);
        setConnectModalOpen(false);
        void hydrateCloudPrefs(seq);
        void fetchClientConfig()
          .then((clientCfg) => {
            if (!isCurrentSession(seq) || !clientCfg) return;
            qc.setQueryData(['client-config', nextIdentity], clientCfg);
            qc.setQueryData(['client-config'], clientCfg);
          })
          .catch(() => {});
        return true;
      } catch (err) {
        if (!isCurrentSession(seq)) return false;
        if (activeSessionKeyRef.current !== null) {
          clearSessionCache('wipe');
          activeSessionKeyRef.current = null;
        }
        if (err instanceof TransportError && err.status === 401) {
          setConnectionError('');
          setAuthUser(null);
          setConnected(false);
          setConnectModalOpen(true);
          return false;
        }
        const msg = err instanceof Error ? err.message : '连接 AVera 服务端失败';
        setConnectionError(msg);
        setAuthUser(null);
        setConnected(false);
        setConnectModalOpen(true);
        return false;
      } finally {
        if (isCurrentSession(seq)) {
          setConnecting(false);
        }
      }
    },
    [clearSessionCache, hydrateCloudPrefs, isCurrentSession, nextSessionSeq, qc],
  );

  const pluginRead = useRef(0);
  const refreshPluginActions = useCallback(async () => {
    const active = captureSession();
    const generation = ++pluginRead.current;
    try {
      const next = await transport.fetchCapabilities();
      if (active() && generation === pluginRead.current) {
        setCapabilities(prev => prev ? { ...prev, plugins: next.plugins } : prev);
      }
    } catch {
      // Do not retain executable actions after a successful removal.
      if (active() && generation === pluginRead.current) {
        setCapabilities(prev => prev ? { ...prev, plugins: undefined } : prev);
      }
    }
  }, [captureSession]);

  const refreshAuthMe = useCallback(async (): Promise<AuthUser | null> => {
    if (transport.isDemoMode()) return authUser;
    const seq = sessionSeqRef.current;
    try {
      const me = await transport.fetchMe();
      if (!isCurrentSession(seq) || transport.isDemoMode()) return null;
      const nextIdentity = getAccountSessionKey(me, transport.getConfig());
      const changed = activeSessionKeyRef.current !== null && activeSessionKeyRef.current !== nextIdentity;
      if (changed) {
        clearSessionCache('switch');
      }
      activeSessionKeyRef.current = nextIdentity;
      setAuthUser(me);
      setCapabilities((prev) => (prev ? { ...prev, role: me.role === 'admin' ? 'admin' : 'viewer' } : prev));
      if (changed) {
        void qc.resetQueries();
      }
      return me;
    } catch {
      return null;
    }
  }, [authUser, clearSessionCache, isCurrentSession, qc]);

  const loginWithPassword = useCallback(
    async (username: string, password: string): Promise<boolean> => {
      const seq = nextSessionSeq();
      setConnectionError('');
      setConnecting(true);
      try {
        await transport.probeBestRoute();
        if (!isCurrentSession(seq)) return false;
        const res = await transport.login(username, password);
        if (!isCurrentSession(seq)) return false;
        browserSignedOut(false);
        if (res.session_notice) {
          pushToast(res.session_notice, 'accent');
        }
        return await connectServer({});
      } catch (err) {
        if (!isCurrentSession(seq)) return false;
        if (err instanceof TransportError && err.status === 429) {
          setConnectionError(`登录失败次数过多，已安全锁定（${err.retryAfter ?? 900} 秒后再试）`);
        } else {
          setConnectionError(err instanceof Error ? err.message : '账号或密码错误');
        }
        return false;
      } finally {
        if (isCurrentSession(seq)) {
          setConnecting(false);
        }
      }
    },
    [connectServer, isCurrentSession, nextSessionSeq, pushToast],
  );

  const setupInitialAdmin = useCallback(
    async (username: string, password: string): Promise<boolean> => {
      const seq = nextSessionSeq();
      setConnectionError('');
      setConnecting(true);
      try {
        await transport.setupAdmin(username, password);
        if (!isCurrentSession(seq)) return false;
        await transport.login(username, password);
        if (!isCurrentSession(seq)) return false;
        browserSignedOut(false);
        setSetupRequired(false);
        return await connectServer({});
      } catch (err) {
        if (!isCurrentSession(seq)) return false;
        setConnectionError(err instanceof Error ? err.message : '初始化管理员失败');
        return false;
      } finally {
        if (isCurrentSession(seq)) {
          setConnecting(false);
        }
      }
    },
    [connectServer, isCurrentSession, nextSessionSeq],
  );

  const completeQrLogin = useCallback(
    async (bearerToken?: string): Promise<boolean> => {
      browserSignedOut(false);
      if (bearerToken) {
        return connectServer({ token: bearerToken });
      }
      return connectServer({});
    },
    [connectServer],
  );

  const loginChannel = useRef<BroadcastChannel | null>(null);

  useEffect(() => {
    if (isTauriRuntime()) return;
    const endElsewhere = () => {
      if (!sharedBrowserLogin()) return;
      nextSessionSeq();
      activeSessionKeyRef.current = null;
      clearSessionCache('wipe');
      transport.setCsrfToken('');
      setToasts([]);
      setAuthUser(null);
      setConnected(false);
      setConnecting(false);
      setCapabilities(null);
      setConnectionError('');
      setConnectModalOpen(true);
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === END_LOGIN && e.newValue) endElsewhere();
    };
    window.addEventListener('storage', onStorage);
    try {
      const channel = new BroadcastChannel(END_LOGIN);
      channel.onmessage = (e) => { if (e.data === 'end') endElsewhere(); };
      loginChannel.current = channel;
    } catch { /* older WebViews use the storage event */ }
    return () => {
      window.removeEventListener('storage', onStorage);
      loginChannel.current?.close();
      loginChannel.current = null;
    };
  }, [clearSessionCache, nextSessionSeq]);

  const logoutSession = useCallback(async () => {
    if (sharedBrowserLogin()) {
      browserSignedOut(true);
      try {
        if (loginChannel.current) loginChannel.current.postMessage('end');
        else {
          localStorage.setItem(END_LOGIN, '1');
          localStorage.removeItem(END_LOGIN);
        }
      } catch { /* storage may be unavailable, always finish this logout */ }
    }
    setToasts([]);
    const seq = nextSessionSeq();
    activeSessionKeyRef.current = null;
    clearSessionCache('wipe');
    setAuthUser(null);
    setConnected(false);
    setConnecting(true);
    setConnectionError('');
    const acknowledged = await transport.logout().catch(() => false);
    if (!isCurrentSession(seq)) return;
    clearSessionCache('wipe');
    setAuthUser(null);
    setConnected(false);
    setConnecting(false);
    setConnectModalOpen(true);
    if (acknowledged) pushToast('已安全退出当前会话', 'info');
    else pushToast('已在本机退出，服务器未确认。联网后可以在账号安全里核对设备。', 'info');
  }, [clearSessionCache, isCurrentSession, nextSessionSeq, pushToast]);

  const enterDemoMode = useCallback(() => {
    void connectServer({ mode: 'demo' });
    pushToast('已进入离线界面预览模式（随时可在右上角切回真实 :8780 服务）', 'accent');
  }, [connectServer, pushToast]);

  useEffect(() => {
    void connectServer({});
    if (isTauriRuntime()) {
      void refreshNativeMpvInfo().then((info) => setMpvInfo(info));
    }
    const unsub = transport.subscribe(() => setTransportCfg(transport.getConfig()));
    return unsub;
  }, [connectServer]);

  const toggleRail = useCallback(() => setRailCollapsed((v) => !v), []);

  const addSavedView = useCallback(
    (view: Omit<SavedView, 'id'>) => {
      const id = `sv-${Date.now()}`;
      setSavedViews((prev) => [...prev, { ...view, id, ownerScope: viewScope }]);
      pushToast(`已保存到常用筛选「${view.name}」`, 'accent');
    },
    [pushToast, viewScope],
  );

  const removeSavedView = useCallback((id: string) => {
    const view = savedViews.find(v => v.id === id);
    if (!view) return;
    const index = allSavedViews.indexOf(view);
    const session = sessionSeqRef.current;
    setSavedViews(prev => prev.filter(v => v !== view));
    pushToast(`已移除常用筛选「${view.name}」`, 'info', {
      label: '撤销',
      run: () => {
        if (sessionSeqRef.current !== session) return;
        setSavedViews(prev => {
          if (prev.some(v => v.id === id)) return prev;
          const next = [...prev];
          const following = allSavedViews.slice(index + 1).find(v => next.includes(v));
          next.splice(following ? next.indexOf(following) : Math.min(index, next.length), 0, view);
          return next;
        });
      },
    });
  }, [allSavedViews, savedViews, pushToast]);

  const openQuickLook = useCallback((item: MediaItem, list: MediaItem[] = []) => {
    setQuickLookItem(item);
    setQuickLookList(list.length > 0 ? list : [item]);
  }, []);

  const closeQuickLook = useCallback(() => setQuickLookItem(null), []);

  const stepQuickLook = useCallback(
    (delta: number) => {
      if (!quickLookItem || quickLookList.length <= 1) return;
      const idx = quickLookList.findIndex((i) => i.id === quickLookItem.id);
      if (idx < 0) return;
      const next = (idx + delta + quickLookList.length) % quickLookList.length;
      setQuickLookItem(quickLookList[next]);
    },
    [quickLookItem, quickLookList],
  );

  const openLightbox = useCallback((images: LightboxImage[], index = 0) => {
    if (images.length === 0) return;
    setLightbox({ images, index: Math.max(0, Math.min(images.length - 1, index)) });
  }, []);

  const closeLightbox = useCallback(() => setLightbox(null), []);

  const stepLightbox = useCallback((delta: number) => {
    setLightbox((prev) => {
      if (!prev || prev.images.length <= 1) return prev;
      const next = (prev.index + delta + prev.images.length) % prev.images.length;
      return { ...prev, index: next };
    });
  }, []);

  const openTagModal = useCallback((item: MediaItem) => setTagModalItem(item), []);
  const closeTagModal = useCallback(() => setTagModalItem(null), []);

  /**
   * 显式精简老板键：纯「瞬间静音 + 暂停 + 最小化（Desktop）/ 纯黑屏（Web）」
   * 彻底移除旧版假计算器 / 假系统监控表格伪装
   */
  const masked = useRef(false);
  const silence = useCallback((media: HTMLMediaElement) => {
    if (!media.muted) media.muted = true;
    if (!media.paused) media.pause();
  }, []);
  React.useLayoutEffect(() => {
    // Also cover late autoplay and source changes while the privacy screen is up.
    const guard = (e: Event) => {
      if (masked.current && e.target instanceof HTMLMediaElement) silence(e.target);
    };
    const events = ['play', 'playing', 'volumechange', 'loadedmetadata'];
    events.forEach(type => document.addEventListener(type, guard, true));
    return () => events.forEach(type => document.removeEventListener(type, guard, true));
  }, [silence]);
  const toggleBossMode = useCallback(() => {
    clearClientDiagnostics();
    masked.current = !masked.current;
    setBossMode(masked.current);
    if (!masked.current) return;
    document.querySelectorAll<HTMLMediaElement>('video, audio').forEach(silence);
    if (isTauriRuntime()) {
      void desktopBridge.mpvCommand('mute', true);
      void desktopBridge.mpvCommand('pause', true);
      void desktopBridge.bossMuteAndMinimize();
    }
  }, [silence]);

  const setHoverContext = useCallback((item: MediaItem | null, list: MediaItem[] = []) => {
    setHoveredItem(item);
    setHoveredList(list);
  }, []);

  const cardTitleFields = cloudPrefs.card_title_fields || DEFAULT_CARD_TITLE_FIELDS;

  const value = useMemo<AppContextValue>(
    () => ({
      themeKey,
      palette,
      setThemeKey,
      prefs,
      updatePrefs,
      cloudPrefs,
      cardTitleFields,
      updateCloudPrefs,
      transportCfg,
      authUser,
      setupRequired,
      connected,
      connecting,
      connectionError,
      capabilities,
      mpvInfo,
      connectServer,
      refreshAuthMe,
      refreshPluginActions,
      loginWithPassword,
      setupInitialAdmin,
      completeQrLogin,
      logoutSession,
      enterDemoMode,
      openConnectModal: () => setConnectModalOpen(true),
      closeConnectModal: () => setConnectModalOpen(false),
      connectModalOpen,
      railCollapsed,
      setRailCollapsed,
      toggleRail,
      savedViews,
      addSavedView,
      removeSavedView,
      quickLookItem,
      quickLookList,
      openQuickLook,
      closeQuickLook,
      stepQuickLook,
      lightbox,
      openLightbox,
      closeLightbox,
      stepLightbox,
      miniPlayer,
      setMiniPlayer,
      tagModalItem,
      openTagModal,
      closeTagModal,
      shortcutsOpen,
      setShortcutsOpen,
      bossMode,
      toggleBossMode,
      hoveredItem,
      hoveredList,
      setHoverContext,
      toasts,
      pushToast,
      captureSession,
    }),
    [
      themeKey,
      palette,
      setThemeKey,
      prefs,
      updatePrefs,
      cloudPrefs,
      cardTitleFields,
      updateCloudPrefs,
      transportCfg,
      authUser,
      setupRequired,
      connected,
      connecting,
      connectionError,
      capabilities,
      mpvInfo,
      connectServer,
      refreshAuthMe,
      refreshPluginActions,
      loginWithPassword,
      setupInitialAdmin,
      completeQrLogin,
      logoutSession,
      enterDemoMode,
      connectModalOpen,
      railCollapsed,
      toggleRail,
      savedViews,
      addSavedView,
      removeSavedView,
      quickLookItem,
      quickLookList,
      openQuickLook,
      closeQuickLook,
      stepQuickLook,
      lightbox,
      openLightbox,
      closeLightbox,
      stepLightbox,
      miniPlayer,
      tagModalItem,
      openTagModal,
      closeTagModal,
      shortcutsOpen,
      bossMode,
      toggleBossMode,
      hoveredItem,
      hoveredList,
      setHoverContext,
      toasts,
      pushToast,
      captureSession,
    ],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
};

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useApp must be used inside AppProvider');
  return ctx;
}
