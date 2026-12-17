import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { NavLink, useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import {
  Bookmark,
  ChevronLeft,
  ChevronRight,
  Compass,
  EyeOff,
  Film,
  Flame,
  Home,
  Keyboard,
  LogOut,
  Maximize2,
  Minus,
  Palette,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Search,
  Settings,
  SlidersHorizontal,
  Tag,
  Trash2,
  User,
  Users,
  X as CloseIcon,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { THEME_PALETTES } from '@/design/palettes';
import { DEFAULT_SHORTCUTS, eventMatchesShortcut, formatShortcutLabel } from '@/design/shortcuts';
import { isTauriRuntime, transport } from '@/adapters/transport';
import { desktopBridge } from '@/adapters/desktop';
import { useNavigationWarmup } from '@/api/warmRoutes';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { setMyRating, toggleFavorite } from '@/api/client';
import { GlassIconButton } from '@/components/ui/GlassKit';
import { TransferEntry } from '@/components/downloads/TransferEntry';
import { GlobalOverlays } from '@/components/overlays/GlobalOverlays';
import { TonightDock, TonightEntry, TonightProvider, useTonight } from '@/components/Tonight';
import {
  useWritingActivity,
  WritingActivityPanel,
  WritingActivityStrip,
  WritingActivityTrigger,
} from '@/components/WritingActivity';

const NAV_GROUPS: Array<{
  label: string;
  items: Array<{ to: string; label: string; icon: React.ComponentType<{ className?: string }>; end?: boolean }>;
}> = [
  {
    label: '观影',
    items: [
      { to: '/', label: '首页', icon: Home, end: true },
      { to: '/library', label: '片库', icon: Film },
      { to: '/facets', label: '分类', icon: Tag },
      { to: '/discover', label: '发现', icon: Compass },
      { to: '/shorts', label: '刷一刷', icon: Flame },
    ],
  },
  {
    label: '人脉',
    items: [
      { to: '/actors', label: '演员', icon: Users },
    ],
  },
  {
    label: '个人',
    items: [{ to: '/mine', label: '我的', icon: User }],
  },
];

const MOBILE_NAV_ITEMS = [
  { to: '/', label: '首页', icon: Home, end: true },
  { to: '/library', label: '片库', icon: Film },
  { to: '/discover', label: '发现', icon: Compass },
  { to: '/mine', label: '我的', icon: User },
];

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
}

const AppShellInner: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const navigate = useNavigate();
  const location = useLocation();
  const navType = useNavigationType();
  const qc = useQueryClient();
  const tonight = useTonight();
  const {
    themeKey,
    setThemeKey,
    prefs,
    updatePrefs,
    railCollapsed,
    toggleRail,
    savedViews,
    removeSavedView,
    quickLookItem,
    openQuickLook,
    closeQuickLook,
    stepQuickLook,
    openTagModal,
    setShortcutsOpen,
    bossMode,
    toggleBossMode,
    hoveredItem,
    hoveredList,
    pushToast,
    connected,
    authUser,
    logoutSession,
    transportCfg,
    capabilities,
    openConnectModal,
  } = useApp();
  useNavigationWarmup(connected && authUser && !bossMode && !transport.isDemoMode()
    ? getAccountSessionKey(authUser, transportCfg) : '', location.pathname);

  const [paletteMenuOpen, setPaletteMenuOpen] = useState(false);
  const paletteMenuRef = useRef<HTMLDivElement | null>(null);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);
  const [writingMenuOpen, setWritingMenuOpen] = useState(false);
  const [pinnedTop, setPinnedTop] = useState(false);
  const [histState, setHistState] = useState<{ idx: number; maxIdx: number }>(() => {
    const idx = typeof window !== 'undefined' && typeof window.history.state?.idx === 'number' ? window.history.state.idx : 0;
    return { idx, maxIdx: idx };
  });
  const isImmersiveRoute =
    location.pathname.startsWith('/play/') || location.pathname.startsWith('/story/');
  const canShowWriting = Boolean(
    connected && authUser && !bossMode && !transport.isDemoMode() && transportCfg.mode !== 'demo',
  );
  const writingSessionKey = canShowWriting && authUser
    ? JSON.stringify([getAccountSessionKey(authUser, transportCfg), transportCfg.serverBase])
    : '';
  const writingActivity = useWritingActivity({ enabled: canShowWriting && !isImmersiveRoute });
  const toggleWritingMenu = () => {
    setWritingMenuOpen((prev) => {
      const next = !prev;
      if (next) {
        tonight.closeDrawer();
        setPaletteMenuOpen(false);
        setAccountMenuOpen(false);
      }
      return next;
    });
  };
  useEffect(() => {
    setWritingMenuOpen(false);
    setAccountMenuOpen(false);
    setPaletteMenuOpen(false);
  }, [writingSessionKey, bossMode, isImmersiveRoute, location.key]);
  const isDesktop = isTauriRuntime();
  const brandLogoSrc = isDesktop ? './app-icon.png' : './logo.png';
  const sc = prefs.shortcuts || DEFAULT_SHORTCUTS;

  const lastPathnameRef = useRef(location.pathname);
  useLayoutEffect(() => {
    const idx = typeof window !== 'undefined' && typeof window.history.state?.idx === 'number' ? window.history.state.idx : 0;
    setHistState((prev) => ({
      idx,
      maxIdx: navType === 'PUSH' ? idx : Math.max(prev.maxIdx, idx),
    }));
    // Switching top-level routes (e.g. Home -> Library) must always start at top before virtualizers measure;
    // preserve scroll on browser Back (POP).
    if (navType !== 'POP' && lastPathnameRef.current !== location.pathname) {
      window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
      document.documentElement.scrollTop = 0;
      document.body.scrollTop = 0;
    }
    lastPathnameRef.current = location.pathname;
  }, [location.key, location.pathname, navType]);

  const canGoBack = histState.idx > 0;
  const canGoForward = histState.idx < histState.maxIdx;

  // 主题/账号菜单点界面任意空白处立即自动收起
  useEffect(() => {
    if (!paletteMenuOpen && !accountMenuOpen) return;
    const onPointerDown = (ev: PointerEvent) => {
      if (paletteMenuOpen && paletteMenuRef.current && !paletteMenuRef.current.contains(ev.target as Node)) {
        setPaletteMenuOpen(false);
      }
      if (accountMenuOpen && accountMenuRef.current && !accountMenuRef.current.contains(ev.target as Node)) {
        setAccountMenuOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    return () => document.removeEventListener('pointerdown', onPointerDown, true);
  }, [paletteMenuOpen, accountMenuOpen]);

  // Opening search pushes one entry on the current page. Results replace it.
  const searchSession = React.useMemo(() => Math.random().toString(36), [authUser?.id, transportCfg.serverBase]);
  const searchOpen = location.state?.searchSession === searchSession;
  const origin = useRef<HTMLElement | null>(null);
  const toggleSearch = React.useCallback(() => {
    if (searchOpen) { navigate(-1); return; }
    origin.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    navigate(location.pathname + location.search + location.hash, {
      state: { ...location.state, searchSession, underlayKey: location.key },
    });
  }, [location, navigate, searchOpen, searchSession]);
  useLayoutEffect(() => {
    if (!searchOpen && origin.current) {
      if (origin.current.isConnected) origin.current.focus({ preventScroll: true });
      origin.current = null;
    }
  }, [searchOpen]);

  const heldKeys = useRef(new Set<string>());
  useLayoutEffect(() => {
    const shield = (e: KeyboardEvent) => {
      const key = e.code || e.key;
      const privacyKey = eventMatchesShortcut(e, sc.bossKey) ||
        ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'b');
      const held = heldKeys.current.has(key);
      if (e.type === 'keyup') heldKeys.current.delete(key);
      if (!bossMode && !(held && (e.repeat || e.type === 'keyup')) &&
          (!privacyKey || document.body.dataset.recordingShortcut === '1')) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (e.type !== 'keydown' || e.repeat) return;
      heldKeys.current.add(key);
      if (privacyKey || (bossMode && e.key === 'Escape')) {
        tonight.closeDrawer();
        setWritingMenuOpen(false);
        toggleBossMode();
      }
    };
    window.addEventListener('keydown', shield, true);
    window.addEventListener('keyup', shield, true);
    return () => {
      window.removeEventListener('keydown', shield, true);
      window.removeEventListener('keyup', shield, true);
    };
  }, [bossMode, sc.bossKey, toggleBossMode, tonight.closeDrawer]);

  // 全局桌面效率快捷键总线（全部读取用户本机自定义 prefs.shortcuts，默认 Ctrl+F 搜索）
  useEffect(() => {
    const onKeyDown = async (e: KeyboardEvent) => {
      // 正在录制自定义快捷键时由 ShortcutsModal 独占捕获
      if (bossMode || e.defaultPrevented || document.body.dataset.recordingShortcut === '1') return;

      // The active review surface owns its shortcuts. The privacy key stays global.
      const reviewOpen = document.querySelector('dialog[data-review-page][open],dialog[data-transfer-panel][open]');
      const choosingDownload = e.target instanceof Element && e.target.closest('[data-download-form]');
      if (reviewOpen || choosingDownload) return;
      // Ctrl/Cmd + F remains the default. Don't steal a custom binding on K.
      if (
        eventMatchesShortcut(e, sc.search) ||
        (eventMatchesShortcut(e, 'Mod+K') &&
          !Object.entries(sc).some(([key, binding]) => key !== 'search' && eventMatchesShortcut(e, binding)))
      ) {
        e.preventDefault();
        tonight.closeDrawer();
        setWritingMenuOpen(false);
        toggleSearch();
        return;
      }
      if (searchOpen) return;
      // Keep the canvas shortcut only on the canvas; never steal keyboard focus.
      if (e.key === 'Tab' && (e.shiftKey || e.target !== document.body ||
          document.querySelector('dialog[open],[role="dialog"]'))) return;

      if (tonight.drawerOpen) {
        return;
      }

      if (e.key === 'Escape' && (paletteMenuOpen || accountMenuOpen || writingMenuOpen)) {
        e.preventDefault();
        setPaletteMenuOpen(false);
        setAccountMenuOpen(false);
        setWritingMenuOpen(false);
        return;
      }

      if (isTypingTarget(e.target)) return;

      // 桌面级浏览器历史导航：Alt + ← 返回上一页，Alt + → 前进
      if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
        if (e.key === 'ArrowLeft') {
          e.preventDefault();
          if (canGoBack) navigate(-1);
          return;
        }
        if (e.key === 'ArrowRight') {
          e.preventDefault();
          if (canGoForward) navigate(1);
          return;
        }
      }

      // QuickLook 快捷键接管
      if (quickLookItem) {
        if (e.key === ' ' || e.key === 'Escape') {
          e.preventDefault();
          closeQuickLook();
        } else if (e.key === 'ArrowRight') {
          e.preventDefault();
          stepQuickLook(1);
        } else if (e.key === 'ArrowLeft') {
          e.preventDefault();
          stepQuickLook(-1);
        }
        return;
      }

      // Eagle 空格键 QuickLook（在任意影片卡片悬停时）
      if (eventMatchesShortcut(e, sc.quickLook) && hoveredItem && !location.pathname.startsWith('/play/')) {
        e.preventDefault();
        openQuickLook(hoveredItem, hoveredList);
        return;
      }

      // Eagle Tab 键无干扰画布（折叠/展开侧栏）
      if (eventMatchesShortcut(e, sc.toggleRail)) {
        e.preventDefault();
        toggleRail();
        return;
      }

      // ? 打开快捷键指南与自定义
      if (eventMatchesShortcut(e, sc.shortcutsHelp)) {
        e.preventDefault();
        setShortcutsOpen((v) => !v);
        return;
      }

      // 悬停卡片快捷键整理：收藏 / 今晚候选 / 1-5 快速打分 / 归类清单
      if (hoveredItem && !e.ctrlKey && !e.metaKey && !e.altKey) {
        if (eventMatchesShortcut(e, sc.favorite)) {
          e.preventDefault();
          const next = !hoveredItem.favorite;
          try {
            await toggleFavorite(hoveredItem.id, next);
            pushToast(`${hoveredItem.number} ${next ? '已加入收藏 ♥' : '已取消收藏'}`, 'accent');
            void qc.invalidateQueries();
          } catch {
            pushToast('收藏操作失败', 'danger');
          }
        } else if (eventMatchesShortcut(e, sc.watchLater)) {
          e.preventDefault();
          tonight.toggle(hoveredItem.id);
        } else if (['1', '2', '3', '4', '5'].includes(e.key)) {
          e.preventDefault();
          const score = Number(e.key);
          try {
            await setMyRating(hoveredItem.id, score);
            pushToast(`${hoveredItem.number} 已打分 ${'★'.repeat(score)}`, 'accent');
            void qc.invalidateQueries();
          } catch {
            pushToast('打分失败', 'danger');
          }
        } else if (eventMatchesShortcut(e, sc.tagModal)) {
          e.preventDefault();
          openTagModal(hoveredItem);
        }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    searchOpen, toggleSearch, bossMode,
    canGoBack,
    canGoForward,
    closeQuickLook,
    hoveredItem,
    hoveredList,
    location.pathname,
    navigate,
    openQuickLook,
    openTagModal,
    accountMenuOpen,
    paletteMenuOpen,
    writingMenuOpen,
    pushToast,
    qc,
    quickLookItem,
    sc,
    setShortcutsOpen,
    stepQuickLook,
    toggleBossMode,
    toggleRail,
    tonight.toggle,
    tonight.closeDrawer,
    tonight.drawerOpen,
  ]);

  return (
    <div className="min-h-screen bg-[var(--bg-root)] text-[var(--text-primary)] flex">
      {/* 左侧可折叠纤细玻璃导轨（桌面端） */}
      {!isImmersiveRoute ? (
        <aside
          className={[
            'hidden md:flex flex-col fixed inset-y-0 left-0 z-30 glass-rail transition-[width] duration-250 ease-out',
            railCollapsed ? 'w-[72px]' : 'w-[224px]',
          ].join(' ')}
        >
          {/* 品牌标识 */}
          <div className="h-16 px-4 flex items-center justify-between gap-2 shrink-0">
            <button
              type="button"
              onClick={() => navigate('/')}
              className="flex items-center gap-2.5 min-w-0 cursor-pointer"
            >
              <img
                src={brandLogoSrc}
                onError={(e) => {
                  (e.currentTarget as HTMLImageElement).src = './app-icon.png';
                }}
                alt="AVera"
                className="w-9 h-9 rounded-xl shadow-[0_4px_16px_rgba(var(--accent-rgb),0.4)] shrink-0"
              />
              {!railCollapsed ? (
                <div className="text-left min-w-0">
                  <div className="text-[15px] font-bold tracking-tight leading-tight">AVera</div>
                  <div className="text-[10px] text-[var(--text-faint)] truncate">
                    {transportCfg.mode === 'demo'
                      ? '离线预览'
                      : capabilities?.version
                        ? `v${capabilities.version}`
                        : '私人影音体验层'}
                  </div>
                </div>
              ) : null}
            </button>
            {!railCollapsed ? (
              <button
                type="button"
                title="收起侧栏 (Tab)"
                onClick={toggleRail}
                className="p-1.5 rounded-lg text-[var(--text-faint)] hover:text-white hover:bg-white/10 transition-colors cursor-pointer"
              >
                <PanelLeftClose className="w-4 h-4" />
              </button>
            ) : null}
          </div>

          {/* 主导航（按观影 / 人脉追更 / 个人分组，消除长列视觉疲劳） */}
          <nav className="px-2.5 py-2 space-y-3 flex-1 overflow-y-auto no-scrollbar">
            {NAV_GROUPS.map((group, gi) => (
              <div key={group.label} className={gi > 0 ? 'pt-2 border-t border-[var(--stroke)]/70 space-y-1' : 'space-y-1'}>
                {!railCollapsed && gi > 0 ? (
                  <div className="px-3 pb-1 text-[10px] font-semibold tracking-wider text-[var(--text-faint)]">
                    {group.label}
                  </div>
                ) : null}
                {group.items.map(({ to, label, icon: Icon, end }) => (
                  <NavLink
                    key={to}
                    to={to}
                    end={end}
                    title={railCollapsed ? label : undefined}
                    className={({ isActive }) => {
                      const active = isActive || (to === '/library' && location.pathname.startsWith('/radar'));
                      return [
                        'flex items-center gap-3 px-3 py-2.5 rounded-2xl text-[13px] font-medium transition-all',
                        railCollapsed ? 'justify-center px-0' : '',
                        active
                          ? 'bg-[rgba(var(--accent-rgb),0.20)] text-[var(--ink)] edge-light edge-light-accent shadow-[0_4px_18px_rgba(var(--accent-rgb),0.18)]'
                          : 'text-[var(--tab-idle)] hover:text-white hover:bg-white/[0.06]',
                      ].join(' ');
                    }}
                  >
                    <Icon className="w-[18px] h-[18px] shrink-0" />
                    {!railCollapsed ? <span className="truncate">{label}</span> : null}
                  </NavLink>
                ))}
              </div>
            ))}

            {/* 常用筛选快捷入口区 */}
            {connected && authUser && !railCollapsed && savedViews.length > 0 ? (
              <div className="pt-5 mt-4 border-t border-[var(--stroke)]">
                <div className="px-3 mb-2 flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-[var(--text-faint)]">
                  <span>常用筛选</span>
                  <span className="text-[10px] font-normal">已保存</span>
                </div>
                <div className="space-y-0.5">
                  {savedViews.map((sv) => (
                    <div
                      key={sv.id}
                      className="group flex items-center justify-between gap-1 px-3 py-2 rounded-xl text-xs text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06] cursor-pointer"
                    >
                      <button type="button" className="flex-1 inline-flex items-center gap-2 min-w-0"
                        onClick={() => navigate(`/library?sv=${encodeURIComponent(sv.id)}`)}>
                        <Bookmark className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                        <span className="truncate">{sv.name}</span>
                      </button>
                      <button
                        type="button"
                        title="删除该常用筛选"
                        onClick={(e) => {
                          e.stopPropagation();
                          removeSavedView(sv.id);
                        }}
                        aria-label={`删除常用筛选 ${sv.name}`}
                        className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100 p-1 rounded hover:text-[var(--danger)] cursor-pointer"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </nav>

          {/* 侧栏底部独立工具停靠区：与观影主列表自然留白隔开，不突兀又一眼找得到 */}
          <div className="p-2.5 border-t border-[var(--stroke)]/70 space-y-1 shrink-0">
            {connected && authUser ? (
              <NavLink
                to={authUser.role === 'admin' ? '/admin' : '/preferences'}
                title={authUser.role === 'admin' ? '管理与设置' : '个人偏好'}
                className={({ isActive }) => {
                  const active =
                    authUser.role === 'admin'
                      ? isActive || location.pathname === '/admin'
                      : isActive || location.pathname === '/preferences';
                  return [
                    'flex items-center gap-3 px-3 py-2 rounded-2xl text-[13px] font-medium transition-all',
                    railCollapsed ? 'justify-center px-0' : '',
                    active
                      ? 'bg-[rgba(var(--accent-rgb),0.18)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.35)]'
                      : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06] border border-transparent',
                  ].join(' ');
                }}
              >
                <Settings className="w-[17px] h-[17px] shrink-0" />
                {!railCollapsed ? (
                  <span className="truncate">{authUser.role === 'admin' ? '管理与设置' : '个人偏好'}</span>
                ) : null}
              </NavLink>
            ) : null}
            {railCollapsed ? (
              <div className="flex justify-center pt-0.5">
                <button
                  type="button"
                  title="展开侧栏 (Tab)"
                  onClick={toggleRail}
                  className="p-2 rounded-xl text-[var(--text-dim)] hover:text-white hover:bg-white/10 cursor-pointer"
                >
                  <PanelLeftOpen className="w-4 h-4" />
                </button>
              </div>
            ) : null}
          </div>
        </aside>
      ) : null}

      {/* 主工作区 */}
      <div
        className={[
          'flex-1 min-w-0 flex flex-col min-h-screen transition-[padding-left] duration-250 ease-out relative',
          isImmersiveRoute ? 'pl-0' : railCollapsed ? 'md:pl-[72px]' : 'md:pl-[224px]',
        ].join(' ')}
      >
        {/* 顶部悬浮液态玻璃顶栏（桌面端支持无边框拖拽 + 置顶迷你窗控制） */}
        {!isImmersiveRoute ? (
          <header
            onMouseDown={(e) => {
              if (isDesktop && e.target === e.currentTarget && e.button === 0) {
                void desktopBridge.startDragging();
              }
            }}
            className="sticky top-0 z-40 px-2.5 max-[360px]:px-1 sm:px-4 lg:px-7 py-3 flex items-center justify-between gap-1.5 max-[360px]:gap-1 sm:gap-3 bg-gradient-to-b from-[var(--bg-root)]/92 via-[var(--bg-root)]/65 to-transparent backdrop-blur-md tauri-drag-region"
          >
            {/* 左侧：全局后退/前进历史导航 + 三维智能搜索入口 */}
            <div className="tauri-no-drag flex items-center gap-1.5 sm:gap-2.5 flex-1 min-w-[82px] max-w-2xl">
              <div className="inline-flex items-center p-0.5 rounded-full glass-bar edge-light-subtle edge-light shrink-0">
                <button
                  type="button"
                  disabled={!canGoBack}
                  onClick={() => navigate(-1)}
                  title="返回上一页 (Alt+←)"
                  aria-label="返回上一页"
                  className={[
                    'w-8 h-8 rounded-full flex items-center justify-center transition-colors',
                    canGoBack
                      ? 'text-white/85 hover:text-white hover:bg-white/12 cursor-pointer'
                      : 'text-white/25 cursor-not-allowed',
                  ].join(' ')}
                >
                  <ChevronLeft className="w-4 h-4" />
                </button>
                <button
                  type="button"
                  disabled={!canGoForward}
                  onClick={() => navigate(1)}
                  title="前进到下一页 (Alt+→)"
                  aria-label="前进到下一页"
                  className={[
                    'w-8 h-8 rounded-full hidden sm:flex items-center justify-center transition-colors',
                    canGoForward
                      ? 'text-white/85 hover:text-white hover:bg-white/12 cursor-pointer'
                      : 'text-white/25 cursor-not-allowed',
                  ].join(' ')}
                >
                  <ChevronRight className="w-4 h-4" />
                </button>
              </div>

              <button
                type="button"
                onClick={() => {
                  tonight.closeDrawer();
                  setWritingMenuOpen(false);
                  toggleSearch();
                }}
                title="搜索影片、演员、番号" aria-label="全局搜索"
                className="flex-1 min-w-9 overflow-hidden max-w-xl h-9 sm:h-10 px-2.5 sm:px-3.5 rounded-full glass-bar edge-light-subtle edge-light flex items-center justify-between gap-3 text-left text-[13px] text-[var(--text-dim)] hover:text-white transition-colors cursor-pointer"
              >
                <span className="inline-flex items-center gap-2.5 min-w-0">
                  <Search className="w-4 h-4 text-[var(--ink)] shrink-0" />
                  <span className="md:hidden whitespace-nowrap">全库搜</span>
                  <span className="hidden md:block truncate">搜演员、片名、番号，或按描述找…</span>
                </span>
                <kbd className="hidden lg:inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-medium bg-white/10 text-white/80 border border-white/15 shrink-0">
                  {formatShortcutLabel(sc.search)}
                </kbd>
              </button>
            </div>

            {/* 右侧快捷控制区 */}
            <div className="tauri-no-drag flex items-center gap-1 max-[360px]:gap-0.5 sm:gap-2 shrink-0 relative">
              <TonightEntry />
              {connected && authUser && !bossMode && !transport.isDemoMode() && (
                <TransferEntry
                  key={JSON.stringify([getAccountSessionKey(authUser, transportCfg), transportCfg.serverBase, authUser.role, authUser.can_download])}
                  onShow={() => { tonight.closeDrawer(); setPaletteMenuOpen(false); setAccountMenuOpen(false); setWritingMenuOpen(false); }}
                />
              )}
              {canShowWriting && (
                <WritingActivityTrigger
                  key={writingSessionKey}
                  activity={writingActivity}
                  open={writingMenuOpen}
                  onToggle={toggleWritingMenu}
                />
              )}
              {/* 成员头像与账号菜单（移动端同样可达，收纳我的/切号/快捷键/退出登录） */}
              <div ref={accountMenuRef} className="relative">
                <button
                  type="button"
                  onClick={() => {
                    tonight.closeDrawer();
                    setPaletteMenuOpen(false);
                    setWritingMenuOpen(false);
                    setAccountMenuOpen((v) => !v);
                  }}
                  title="账号与连接菜单"
                  aria-label="账号与连接菜单"
                  className="inline-flex items-center gap-2 h-9 px-2 sm:pl-2 sm:pr-3 rounded-full glass-capsule text-xs cursor-pointer"
                >
                  {connected && authUser ? (
                    <span className="w-5 h-5 rounded-full overflow-hidden bg-[var(--accent)] text-[var(--on-accent)] text-[10px] font-bold flex items-center justify-center shrink-0">
                      {authUser.avatar_url ? (
                        <img
                          src={transport.resolveMediaUrl(authUser.avatar_url)}
                          alt={authUser.display_name || authUser.username}
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        (authUser.display_name || authUser.username || 'U').slice(0, 1).toUpperCase()
                      )}
                    </span>
                  ) : (
                    <span
                      className={[
                        'w-2 h-2 rounded-full ml-1',
                        transportCfg.mode === 'demo'
                          ? 'bg-[var(--gold)]'
                          : connected
                            ? 'bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.7)]'
                            : 'bg-[var(--danger)]',
                      ].join(' ')}
                    />
                  )}
                  <span className="hidden lg:inline max-w-[96px] truncate">
                    {transportCfg.mode === 'demo'
                      ? '离线预览'
                      : connected
                        ? authUser?.display_name || authUser?.username || '已连接'
                        : '未登录'}
                  </span>
                </button>
                {accountMenuOpen ? (
                  <div className="absolute right-0 mt-2 w-56 p-2 rounded-2xl glass-bar edge-light z-50 space-y-1 shadow-2xl text-xs">
                    <div className="px-2.5 py-2 border-b border-[var(--stroke)]">
                      <div className="font-semibold text-white truncate">
                        {transportCfg.mode === 'demo'
                          ? '离线预览'
                          : authUser?.display_name || authUser?.username || '未登录'}
                      </div>
                      <div className="text-[10px] text-[var(--text-faint)] mt-0.5 truncate">
                        {transportCfg.mode === 'demo'
                          ? '演示模式 · 本地样本'
                          : connected
                            ? authUser?.role === 'admin'
                              ? '管理员账号'
                              : '成员账号'
                            : '尚未连接服务'}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setAccountMenuOpen(false);
                        navigate('/mine');
                      }}
                      className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[var(--text-primary)] hover:bg-white/[0.08] cursor-pointer text-left"
                    >
                      <User className="w-3.5 h-3.5 text-[var(--ink)]" /> 我的空间与收藏
                    </button>
                    {connected && authUser?.role === 'admin' ? (
                      <button
                        type="button"
                        onClick={() => {
                          setAccountMenuOpen(false);
                          navigate('/admin');
                        }}
                        className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[var(--text-primary)] hover:bg-white/[0.08] cursor-pointer text-left"
                      >
                        <Settings className="w-3.5 h-3.5 text-[var(--ink)]" /> 管理与设置
                      </button>
                    ) : null}
                    {connected && authUser ? (
                      <button
                        type="button"
                        onClick={() => {
                          setAccountMenuOpen(false);
                          navigate(
                            authUser.role === 'admin'
                              ? '/admin?tab=preferences&sub=layout'
                              : '/preferences?sub=layout',
                          );
                        }}
                        className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[var(--text-primary)] hover:bg-white/[0.08] cursor-pointer text-left"
                      >
                        <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--text-dim)]" /> 个人偏好
                      </button>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => {
                        setAccountMenuOpen(false);
                        setShortcutsOpen(true);
                      }}
                      className="w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl text-[var(--text-primary)] hover:bg-white/[0.08] cursor-pointer text-left"
                    >
                      <span className="inline-flex items-center gap-2.5">
                        <Keyboard className="w-3.5 h-3.5 text-[var(--text-dim)]" /> 快捷键指南
                      </span>
                      <kbd className="px-1.5 py-0.5 rounded bg-white/10 text-[10px] text-[var(--text-faint)]">?</kbd>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setAccountMenuOpen(false);
                        openConnectModal();
                      }}
                      className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[var(--text-primary)] hover:bg-white/[0.08] cursor-pointer text-left"
                    >
                      <Settings className="w-3.5 h-3.5 text-[var(--text-dim)]" /> 切换账号 / 服务器连接
                    </button>
                    {connected && transportCfg.mode !== 'demo' ? (
                      <div className="pt-1 mt-1 border-t border-[var(--stroke)]">
                        <button
                          type="button"
                          onClick={() => {
                            setAccountMenuOpen(false);
                            tonight.clearOnLogout();
                            void logoutSession();
                          }}
                          className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[var(--danger)] hover:bg-[var(--danger)]/12 cursor-pointer text-left"
                        >
                          <LogOut className="w-3.5 h-3.5" /> 退出登录
                        </button>
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </div>

              {/* 8 套宝石色系即时切换（点界面任意空白处自动收起） */}
              <div ref={paletteMenuRef} className="relative">
                <GlassIconButton
                  round
                  active={paletteMenuOpen}
                  title="切换 8 套暗夜宝石主题与视觉偏好"
                  onClick={() => {
                    setAccountMenuOpen(false);
                    setWritingMenuOpen(false);
                    setPaletteMenuOpen((v) => !v);
                  }}
                >
                  <Palette className="w-4 h-4" />
                </GlassIconButton>
                {paletteMenuOpen ? (
                  <div className="absolute -right-9 sm:right-0 mt-2 w-72 max-w-[calc(100vw-16px)] p-3.5 rounded-2xl glass-bar edge-light z-50 space-y-3 shadow-2xl">
                      <div>
                        <div className="text-xs font-semibold text-[var(--text-primary)] mb-2 px-1">
                          暗夜液态玻璃 · 8 套宝石色系
                        </div>
                        <div className="grid grid-cols-2 gap-1.5">
                          {THEME_PALETTES.map((p) => {
                            const active = p.key === themeKey;
                            return (
                              <button
                                key={p.key}
                                type="button"
                                onClick={() => setThemeKey(p.key, true)}
                                className={[
                                  'flex items-center gap-2 px-2.5 py-2 rounded-xl text-left transition-colors cursor-pointer',
                                  active
                                    ? 'bg-[rgba(var(--accent-rgb),0.22)] border border-[rgba(var(--ink-rgb),0.5)]'
                                    : 'hover:bg-white/[0.07] border border-transparent',
                                ].join(' ')}
                              >
                                <span
                                  className="w-4 h-4 rounded-full shrink-0 border border-white/25"
                                  style={{ background: `linear-gradient(135deg, ${p.accent}, ${p.accent2})` }}
                                />
                                <div className="min-w-0">
                                  <div className="text-xs font-medium text-white leading-tight">{p.name}</div>
                                  <div className="text-[10px] text-[var(--text-faint)] truncate">{p.hint}</div>
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      <div className="pt-2.5 border-t border-[var(--stroke)] space-y-2 text-xs px-1">
                        <div className="text-[11px] font-semibold text-[var(--text-faint)]">视觉与播放偏好</div>
                        <label className="flex items-center justify-between cursor-pointer">
                          <span className="text-[var(--text-dim)]">随片氛围光</span>
                          <input
                            type="checkbox"
                            checked={prefs.ambientGlow}
                            onChange={(e) => updatePrefs({ ambientGlow: e.target.checked })}
                            className="accent-[var(--accent)]"
                          />
                        </label>
                        <label className="flex items-center justify-between cursor-pointer">
                          <span className="text-[var(--text-dim)]">悬停预览剧照</span>
                          <input
                            type="checkbox"
                            checked={prefs.hoverScrub}
                            onChange={(e) => updatePrefs({ hoverScrub: e.target.checked })}
                            className="accent-[var(--accent)]"
                          />
                        </label>
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[var(--text-dim)]">默认外部播放器</span>
                          <select
                            value={prefs.defaultExternalPlayer}
                            onChange={(e) =>
                              updatePrefs({
                                defaultExternalPlayer: e.target.value as 'mpv' | 'potplayer' | 'iina' | 'vlc' | 'infuse',
                              })
                            }
                            className="px-2 py-1 rounded-lg bg-white/10 border border-[var(--stroke)] text-[11px] text-white focus:outline-none"
                          >
                            <option value="mpv" className="bg-[var(--bg-raised)]">mpv</option>
                            <option value="potplayer" className="bg-[var(--bg-raised)]">PotPlayer</option>
                            <option value="iina" className="bg-[var(--bg-raised)]">IINA</option>
                            <option value="vlc" className="bg-[var(--bg-raised)]">VLC</option>
                            <option value="infuse" className="bg-[var(--bg-raised)]">Infuse</option>
                          </select>
                        </div>
                      </div>
                    </div>
                ) : null}
              </div>

              {/* 老板键（纯静音暂停 + 最小化/黑屏，无假伪装界面） */}
              <GlassIconButton round title={`老板键：瞬间静音暂停并最小化/黑屏 (${formatShortcutLabel(sc.bossKey)})`} onClick={toggleBossMode}>
                <EyeOff className="w-4 h-4" />
              </GlassIconButton>

              {/* Tauri 2 桌面端无边框沉浸窗控制按钮 */}
              {isDesktop ? (
                <div className="flex items-center gap-1 pl-2 ml-1 border-l border-[var(--stroke)]">
                  <GlassIconButton
                    round
                    active={pinnedTop}
                    title={pinnedTop ? '取消置顶' : '窗口置顶（迷你伴随小窗）'}
                    onClick={() => {
                      const next = !pinnedTop;
                      setPinnedTop(next);
                      void desktopBridge.setAlwaysOnTop(next);
                      pushToast(next ? '已开启窗口置顶' : '已取消窗口置顶', 'accent');
                    }}
                  >
                    <Pin className="w-3.5 h-3.5" />
                  </GlassIconButton>
                  <GlassIconButton round title="最小化" onClick={() => void desktopBridge.minimize()}>
                    <Minus className="w-3.5 h-3.5" />
                  </GlassIconButton>
                  <GlassIconButton round title="最大化 / 还原" onClick={() => void desktopBridge.toggleMaximize()}>
                    <Maximize2 className="w-3.5 h-3.5" />
                  </GlassIconButton>
                  <GlassIconButton
                    round
                    title="关闭窗口"
                    onClick={() => void desktopBridge.close()}
                    className="hover:!bg-[var(--danger)]/30 hover:!text-white"
                  >
                    <CloseIcon className="w-3.5 h-3.5" />
                  </GlassIconButton>
                </div>
              ) : null}
            </div>
          </header>
        ) : null}

        {!isImmersiveRoute && canShowWriting ? (
          <WritingActivityStrip
            key={writingSessionKey}
            activity={writingActivity}
            open={writingMenuOpen}
            onToggle={toggleWritingMenu}
          />
        ) : null}

        {/* 页面内容 */}
        <main className={isImmersiveRoute ? 'flex-1' : 'flex-1 px-4 md:px-7 pb-24 md:pb-12'}>
          {connected && authUser ? children : null}
        </main>
      </div>

      {/* 窄屏响应式悬浮底栏（核心主入口，高遮蔽防透字） */}
      {!isImmersiveRoute ? (
        <nav className="md:hidden fixed bottom-3 inset-x-3 z-30 h-14 px-2 rounded-full glass-nav-mobile flex items-center justify-around">
          {MOBILE_NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) => {
                const active = isActive || (to === '/library' && location.pathname.startsWith('/radar'));
                return [
                  'flex flex-col items-center justify-center gap-0.5 px-3 py-1 rounded-full text-[10px] font-medium transition-colors',
                  active ? 'text-[var(--ink)] bg-[rgba(var(--accent-rgb),0.24)]' : 'text-[var(--tab-idle)]',
                ].join(' ');
              }}
            >
              <Icon className="w-4 h-4" />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
      ) : null}

      {/* 今晚候选浮条与并排比对抽屉 */}
      <TonightDock />

      {/* 写作记录悬浮面板（仅登录、非遮挡、非演示且展开时挂载） */}
      {!isImmersiveRoute && canShowWriting && writingMenuOpen ? (
        <WritingActivityPanel
          key={writingSessionKey}
          activity={writingActivity}
          onClose={() => setWritingMenuOpen(false)}
        />
      ) : null}

      {/* 全局浮层：老板键 / QuickLook / Ctrl+K 三维搜索 / 快捷清单 / 连接配置 / 快捷键指南 / Toast */}
      <GlobalOverlays searchOpen={searchOpen} />
    </div>
  );
};

export const AppShell: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <TonightProvider>
    <AppShellInner>{children}</AppShellInner>
  </TonightProvider>
);
