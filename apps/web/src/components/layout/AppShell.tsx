import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { NavLink, useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clapperboard,
  Compass,
  Download,
  EyeOff,
  Film,
  Flame,
  Home,
  Image as ImageIcon,
  Keyboard,
  Layers,
  LogOut,
  Maximize2,
  MessageSquarePlus,
  Minus,
  Palette,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Plus,
  Radar,
  Search,
  Server,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Tag,
  User,
  Users,
  X as CloseIcon,
} from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchSmartGroupsV1 } from '@/api/averaV1';
import { PREF_TAB_TO_SUB, resolveAdminTab, tabMatchesNavKey, WORKBENCH_GROUPS, type AdminTab } from '@/components/admin/settingsNav';
import { THEME_PALETTES } from '@/design/palettes';
import { DEFAULT_SHORTCUTS, eventMatchesShortcut, formatShortcutLabel } from '@/design/shortcuts';
import { isTauriRuntime, transport } from '@/adapters/transport';
import { desktopBridge } from '@/adapters/desktop';
import { useNavigationWarmup } from '@/api/warmRoutes';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { installGlobalErrorCapture, recordRouteVisit } from '@/state/diagnosticsBuffer';
import { fetchClientConfig, setMyRating, toggleFavorite } from '@/api/client';
import { GlassIconButton } from '@/components/ui/GlassKit';
import { GlobalConfirmHost } from '@/components/ui/ConfirmDialog';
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
  key: string;
  label?: string;
  items: Array<{ to: string; label: string; icon: React.ComponentType<{ className?: string }>; end?: boolean }>;
}> = [
  {
    key: 'browse',
    items: [
      { to: '/', label: '首页', icon: Home, end: true },
      { to: '/library', label: '片库', icon: Film },
      { to: '/discover', label: '发现', icon: Compass },
      { to: '/shorts', label: '刷一刷', icon: Flame },
    ],
  },
  {
    key: 'explore',
    label: '探索',
    items: [
      { to: '/actors', label: '演员', icon: Users },
      { to: '/discover?tab=gallery', label: '视觉画廊', icon: ImageIcon },
      { to: '/discover?tab=plot', label: '故事书架', icon: BookOpen },
      { to: '/facets', label: '分类', icon: Tag },
    ],
  },
  {
    key: 'personal',
    label: '追新与个人',
    items: [
      { to: '/radar', label: '订阅雷达', icon: Radar },
      { to: '/downloads', label: '下载中心', icon: Download },
      { to: '/mine', label: '我的', icon: User },
      { to: '/feedback', label: '问题反馈', icon: MessageSquarePlus },
    ],
  },
];

const MOBILE_NAV_ITEMS = [
  { to: '/', label: '首页', icon: Home, end: true },
  { to: '/library', label: '片库', icon: Film },
  { to: '/discover', label: '发现', icon: Compass },
  { to: '/radar', label: '追更', icon: Radar },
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

  useEffect(() => {
    installGlobalErrorCapture();
  }, []);

  useEffect(() => {
    if (!bossMode) recordRouteVisit(location.pathname);
  }, [location.pathname, bossMode]);

  const [paletteMenuOpen, setPaletteMenuOpen] = useState(false);
  const paletteMenuRef = useRef<HTMLDivElement | null>(null);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);
  const [writingMenuOpen, setWritingMenuOpen] = useState(false);
  const [sidebarGroupsExpanded, setSidebarGroupsExpanded] = useState(false);
  const [advancedSettingsOpen, setAdvancedSettingsOpen] = useState(false);
  const isSettingsRoute = location.pathname === '/admin' || location.pathname === '/preferences';
  const [settingsDrawerOpen, setSettingsDrawerOpen] = useState(isSettingsRoute);
  const settingsList = useRef<HTMLDivElement>(null);
  const settingsButton = useRef<HTMLButtonElement>(null);
  const prevIsSettingsRouteRef = useRef(isSettingsRoute);
  const [pinnedTop, setPinnedTop] = useState(false);
  const sidebarReady = Boolean(connected && authUser && !bossMode && !railCollapsed && !transport.isDemoMode()
    && !location.pathname.startsWith('/play/') && !location.pathname.startsWith('/story/'));
  const sidebarOwner = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  useEffect(() => setSidebarGroupsExpanded(false), [sidebarOwner]);
  const { data: smartGroups = [] } = useQuery({
    queryKey: ['smart-groups', sidebarOwner],
    queryFn: fetchSmartGroupsV1,
    enabled: sidebarReady,
  });
  // The sidebar needs counts only. Do not build a second home feed.
  const { data: librarySummary } = useQuery({
    queryKey: ['client-config', sidebarOwner],
    queryFn: fetchClientConfig,
    enabled: sidebarReady,
    staleTime: 300_000,
  });
  const sidebarGroups = React.useMemo(
    () =>
      smartGroups.filter((g) => g.visibility_mode !== 'private' && g.pinned !== false),
    [smartGroups],
  );
  // 严控侧栏注意力预算：短剧频道承接本地短剧库、在看追更与搜补集，国产/网黄在有内容时展示
  const sidebarFormatHubs = React.useMemo(() => {
    const cats = librarySummary?.content_types ?? [];
    const hubs: Array<{ key: string; label: string; to: string; icon: React.ComponentType<{ className?: string }>; count?: number }> = [];
    const dramaCount = librarySummary?.owned_counts?.comic_3d ?? 0;
    hubs.push({
      key: 'dramas',
      label: '短剧',
      to: '/dramas',
      icon: Clapperboard,
      count: dramaCount > 0 ? dramaCount : undefined,
    });
    const creatorCat = cats.find((c) => c.key === 'cn_selfie' && c.count > 0);
    if (creatorCat) {
      hubs.push({ key: 'cn_selfie', label: '国产/网黄', to: '/influencers', icon: Sparkles, count: creatorCat.count });
    }
    return hubs;
  }, [librarySummary]);
  const activeGroupKey = React.useMemo(
    () => (location.pathname === '/library' ? new URLSearchParams(location.search).get('group') || '' : ''),
    [location.pathname, location.search],
  );
  const activeCategoryKey = React.useMemo(
    () => (location.pathname === '/library' ? new URLSearchParams(location.search).get('ct') || '' : ''),
    [location.pathname, location.search],
  );
  const isAdminUser = Boolean(authUser?.role === 'admin' && (!capabilities || capabilities.role === 'admin'));
  const activeSettingsTab: AdminTab = React.useMemo(() => {
    const sp = new URLSearchParams(location.search);
    if (location.pathname === '/preferences') {
      const sub = (sp.get('sub') ?? '').trim().toLowerCase();
      if (sub === 'account') return 'pref-account';
      if (sub === 'about') return 'pref-about';
      return 'pref-layout';
    }
    return resolveAdminTab(sp);
  }, [location.pathname, location.search]);
  useEffect(() => {
    const pane = settingsList.current;
    if (!pane || !settingsDrawerOpen || railCollapsed) return;
    const current = pane.querySelector<HTMLButtonElement>('[aria-current="page"]');
    if (current) current.scrollIntoView({ block: 'nearest' });
    else pane.scrollTop = 0;
  }, [settingsDrawerOpen, activeSettingsTab, isAdminUser, railCollapsed]);
  const visibleSettingsGroups = React.useMemo(
    () => WORKBENCH_GROUPS.filter((g) => !g.adminOnly || isAdminUser),
    [isAdminUser],
  );
  useEffect(() => {
    const prev = prevIsSettingsRouteRef.current;
    if (isSettingsRoute && !prev) {
      setSettingsDrawerOpen(true);
    } else if (!isSettingsRoute) {
      setSettingsDrawerOpen(false);
    }
    prevIsSettingsRouteRef.current = isSettingsRoute;
  }, [isSettingsRoute]);
  useEffect(() => {
    if (railCollapsed) setSettingsDrawerOpen(false);
  }, [railCollapsed]);
  const [histState, setHistState] = useState<{ idx: number; maxIdx: number }>(() => {
    const idx = typeof window !== 'undefined' && typeof window.history.state?.idx === 'number' ? window.history.state.idx : 0;
    return { idx, maxIdx: idx };
  });
  const [subViewDepth, setSubViewDepth] = useState<number>(() =>
    typeof window !== 'undefined'
      ? ((window as unknown as { __averaSubViewDepth?: number }).__averaSubViewDepth ?? 0)
      : 0,
  );
  useEffect(() => {
    const onDepth = (ev: Event) => {
      const detail = (ev as CustomEvent<{ depth?: number }>).detail;
      const next = typeof detail?.depth === 'number' && detail.depth > 0 ? detail.depth : 0;
      setSubViewDepth(next);
    };
    window.addEventListener('avera:subview-depth', onDepth);
    return () => window.removeEventListener('avera:subview-depth', onDepth);
  }, []);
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
  const canStepBack = canGoBack || subViewDepth > 0;
  const canGoForward = histState.idx < histState.maxIdx;
  const handleNavBack = React.useCallback(() => {
    const ev = new CustomEvent('avera:nav-back', { cancelable: true });
    if (!window.dispatchEvent(ev)) return;
    if (canGoBack) navigate(-1);
  }, [canGoBack, navigate]);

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
          if (canStepBack) handleNavBack();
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
    canStepBack,
    handleNavBack,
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
          <div className="h-16 px-4 flex items-center justify-between gap-2 shrink-0 z-20">
            <button
              type="button"
              onClick={() => {
                setSettingsDrawerOpen(false);
                navigate('/');
              }}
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

          {/* 主导航与左下角从下往上长出的设置抽屉（共享同一根 224px 侧栏，杜绝双边栏） */}
          <div className="relative flex-1 min-h-0 overflow-hidden">
            <nav
              inert={settingsDrawerOpen && !railCollapsed}
              aria-hidden={settingsDrawerOpen && !railCollapsed ? true : undefined}
              className={[
                'h-full px-2.5 py-2 space-y-3.5 overflow-y-auto no-scrollbar transition-opacity duration-200',
                settingsDrawerOpen && !railCollapsed ? 'opacity-20 pointer-events-none select-none' : 'opacity-100',
              ].join(' ')}
            >
              {NAV_GROUPS.map((group, gi) => (
                <div
                  key={group.key}
                  className={
                    railCollapsed && gi > 0
                      ? 'pt-2.5 border-t border-white/[0.06] space-y-0.5'
                      : 'space-y-0.5'
                  }
                >
                  {!railCollapsed && group.label ? (
                    <div className="px-3 pb-1 text-[10.5px] font-medium tracking-[0.06em] text-white/32 select-none">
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
                        const discoverTab = location.pathname === '/discover'
                          ? (new URLSearchParams(location.search).get('tab') || '')
                          : '';
                        const active =
                          to === '/discover?tab=gallery'
                            ? location.pathname === '/discover' && (discoverTab === 'gallery' || discoverTab === 'visual')
                            : to === '/discover?tab=plot'
                              ? (location.pathname === '/discover' && (discoverTab === 'plot' || discoverTab === 'analyzed'))
                                || location.pathname.startsWith('/story/')
                              : to === '/discover'
                                ? location.pathname === '/discover' && !['gallery', 'visual', 'plot', 'analyzed'].includes(discoverTab)
                                : to === '/library'
                                  ? isActive &&
                                    !activeGroupKey &&
                                    activeCategoryKey !== 'cn_selfie' &&
                                    !location.pathname.startsWith('/library/picks') &&
                                    !location.pathname.startsWith('/library/dramas')
                                  : to === '/radar'
                                    ? isActive || location.pathname.startsWith('/library/picks')
                                    : isActive;
                        return [
                          'flex items-center gap-2.5 px-3 py-[7px] rounded-xl text-[13px] font-medium transition-all',
                          railCollapsed ? 'justify-center px-0 py-2' : '',
                          active
                            ? 'bg-[rgba(var(--accent-rgb),0.17)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.26)] shadow-[0_2px_12px_rgba(var(--accent-rgb),0.14)]'
                            : 'text-[var(--tab-idle)] border border-transparent hover:text-white hover:bg-white/[0.055]',
                        ].join(' ');
                      }}
                    >
                      <Icon className="w-[16px] h-[16px] shrink-0 opacity-90" />
                      {!railCollapsed ? <span className="truncate">{label}</span> : null}
                    </NavLink>
                  ))}
                </div>
              ))}

              {/* 侧栏频道与我的片单：与主导航完全统一字号、行高、圆角与精致线性图标（不再混入黄色系统 Emoji） */}
              {sidebarReady ? (
                <div className="space-y-3.5">
                  {sidebarFormatHubs.length > 0 ? (
                    <div className="space-y-0.5">
                      <div className="px-3 pb-1 text-[10.5px] font-medium tracking-[0.06em] text-white/32 select-none">
                        专有频道
                      </div>
                      {sidebarFormatHubs.map(({ key, label, to, icon: Icon, count }) => {
                        const active =
                          key === 'dramas'
                            ? location.pathname.startsWith('/dramas') || location.pathname.startsWith('/library/dramas')
                            : location.pathname.startsWith('/influencers') ||
                              (location.pathname === '/library' && activeCategoryKey === 'cn_selfie');
                        return (
                          <button
                            key={key}
                            type="button"
                            onClick={() => navigate(to)}
                            className={[
                              'w-full flex items-center justify-between gap-2 px-3 py-[7px] rounded-xl text-[13px] font-medium transition-all cursor-pointer text-left',
                              active
                                ? 'bg-[rgba(var(--accent-rgb),0.17)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.26)] shadow-[0_2px_12px_rgba(var(--accent-rgb),0.14)]'
                                : 'text-[var(--tab-idle)] border border-transparent hover:text-white hover:bg-white/[0.055]',
                            ].join(' ')}
                          >
                            <span className="inline-flex items-center gap-2.5 min-w-0">
                              <Icon className="w-[16px] h-[16px] shrink-0 opacity-90" />
                              <span className="truncate">{label}</span>
                            </span>
                            {typeof count === 'number' ? (
                              <span className="text-[11px] tabular-nums text-white/35 shrink-0">
                                {count}
                              </span>
                            ) : null}
                          </button>
                        );
                      })}
                    </div>
                  ) : null}

                  <div className="space-y-0.5">
                    <div className="px-3 pb-1 flex items-center justify-between gap-2">
                      <span className="text-[10.5px] font-medium tracking-[0.06em] text-white/32 select-none">
                        我的片单
                      </span>
                      <button
                        type="button"
                        title="前往筛选并保存为新分组"
                        aria-label="新建分组"
                        onClick={() => navigate('/advanced-filter')}
                        className="p-0.5 rounded-md text-white/40 hover:text-[var(--ink)] hover:bg-white/[0.08] transition-colors cursor-pointer"
                      >
                        <Plus className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    {sidebarGroups.length > 0 ? (
                      <div className="space-y-0.5">
                        {(sidebarGroupsExpanded ? sidebarGroups : sidebarGroups.slice(0, 4)).map((g) => {
                          const isCurrentGroup = activeGroupKey === g.group_key;
                          const isPlainFolderEmoji = !g.icon || g.icon === '📁' || g.icon === '📂' || g.icon === '🗂' || g.icon === '🗂️';
                          return (
                            <button
                              key={g.group_key}
                              type="button"
                              onClick={() => navigate(`/library?group=${encodeURIComponent(g.group_key)}`)}
                              className={[
                                'w-full flex items-center justify-between gap-2 px-3 py-[7px] rounded-xl text-[13px] font-medium transition-all cursor-pointer text-left',
                                isCurrentGroup
                                  ? 'bg-[rgba(var(--accent-rgb),0.17)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.26)] shadow-[0_2px_12px_rgba(var(--accent-rgb),0.14)]'
                                  : 'text-[var(--tab-idle)] border border-transparent hover:text-white hover:bg-white/[0.055]',
                              ].join(' ')}
                            >
                              <span className="inline-flex items-center gap-2.5 min-w-0">
                                {isPlainFolderEmoji ? (
                                  <Layers className="w-[15px] h-[15px] shrink-0 opacity-75" />
                                ) : (
                                  <span className="text-[13px] leading-none shrink-0" aria-hidden="true">{g.icon}</span>
                                )}
                                <span className="truncate">{g.name}</span>
                              </span>
                              <span className="text-[11px] tabular-nums text-white/35 shrink-0">
                                {g.item_count}
                              </span>
                            </button>
                          );
                        })}
                        {sidebarGroups.length > 4 ? (
                          <button
                            type="button"
                            onClick={() => setSidebarGroupsExpanded((v) => !v)}
                            className="w-full px-3 py-1.5 text-left text-[11px] text-white/35 hover:text-[var(--ink)] transition-colors cursor-pointer"
                          >
                            {sidebarGroupsExpanded ? '收起片单' : `展开全部 ${sidebarGroups.length} 个片单`}
                          </button>
                        ) : null}
                      </div>
                    ) : (
                      <p className="px-3 py-1 text-[11px] leading-relaxed text-white/30">
                        在片库保存并固定片单后，会显示在这里一键直达。
                      </p>
                    )}
                  </div>
                </div>
              ) : null}
            </nav>

            {/* 从左下角向上长出的设置分组抽屉：点击菜单项不自动收起，再点左下角管理按钮收起 */}
            {connected && authUser && !railCollapsed ? (
              <nav
                id="settings-sidebar"
                onKeyDown={(e) => {
                  if (e.key !== 'Escape' || e.defaultPrevented) return;
                  e.preventDefault();
                  e.stopPropagation();
                  setSettingsDrawerOpen(false);
                  settingsButton.current?.focus({ preventScroll: true });
                }}
                aria-label="管理与设置分区"
                inert={!settingsDrawerOpen}
                aria-hidden={!settingsDrawerOpen}
                className={[
                  'absolute inset-0 z-10 flex flex-col bg-[var(--bg-root)]/96 backdrop-blur-2xl border-t border-[var(--stroke-hi)]/70 transition-all duration-250 ease-out',
                  settingsDrawerOpen
                    ? 'translate-y-0 opacity-100 pointer-events-auto'
                    : 'translate-y-full opacity-0 pointer-events-none',
                ].join(' ')}
              >
                <div ref={settingsList} className="flex-1 overflow-y-auto overscroll-contain px-2.5 py-2.5 space-y-2.5">
                  {visibleSettingsGroups.map((g, gi) => {
                    const hasActiveChild = isSettingsRoute && g.tabs.some((t) => tabMatchesNavKey(activeSettingsTab, t.key));
                    const groupOpen = !g.collapsible || advancedSettingsOpen || hasActiveChild;
                    return (
                    <div
                      key={g.group}
                      className={gi > 0 ? 'pt-2 border-t border-[var(--stroke)]/70 space-y-0.5' : 'space-y-0.5'}
                    >
                      {g.collapsible ? (
                        <button
                          type="button"
                          tabIndex={settingsDrawerOpen ? 0 : -1}
                          aria-expanded={groupOpen}
                          onClick={() => setAdvancedSettingsOpen((v) => !v)}
                          className="w-full flex items-center justify-between gap-1.5 px-2.5 py-1 text-[10.5px] font-semibold tracking-wider text-[var(--text-faint)] hover:text-white transition-colors cursor-pointer text-left"
                        >
                          <span className="truncate">{groupOpen ? g.group : (g.collapsedLabel || g.group)}</span>
                          <ChevronRight className={`w-3 h-3 shrink-0 transition-transform ${groupOpen ? 'rotate-90' : ''}`} />
                        </button>
                      ) : (
                        <div className="px-2.5 pb-1 text-[10.5px] font-semibold tracking-wider text-[var(--text-faint)]">
                          {g.group}
                        </div>
                      )}
                      {groupOpen ? g.tabs.map(({ key, label, icon: Icon }) => {
                        const active = isSettingsRoute && tabMatchesNavKey(activeSettingsTab, key);
                        return (
                          <button
                            key={key}
                            type="button"
                            tabIndex={settingsDrawerOpen ? 0 : -1}
                            aria-current={active ? 'page' : undefined}
                            onClick={() => {
                              if (isAdminUser) {
                                navigate(`/admin?tab=${encodeURIComponent(key)}`);
                              } else {
                                const sub = PREF_TAB_TO_SUB[key] ?? 'layout';
                                navigate(`/preferences?sub=${encodeURIComponent(sub)}`);
                              }
                            }}
                            className={[
                              'w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-xl text-[12.5px] font-medium transition-colors text-left cursor-pointer',
                              active
                                ? 'bg-[rgba(var(--accent-rgb),0.20)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.32)] shadow-[0_2px_12px_rgba(var(--accent-rgb),0.14)]'
                                : 'text-[var(--tab-idle)] hover:text-white hover:bg-white/[0.06] border border-transparent',
                            ].join(' ')}
                          >
                            <Icon className="w-3.5 h-3.5 shrink-0" />
                            <span className="truncate">{label}</span>
                          </button>
                        );
                      }) : null}
                    </div>
                    );
                  })}
                  <div className="pt-2 border-t border-[var(--stroke)]/70">
                    <button
                      type="button"
                      tabIndex={settingsDrawerOpen ? 0 : -1}
                      onClick={openConnectModal}
                      className="w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-xl text-[12px] text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06] transition-colors text-left cursor-pointer"
                    >
                      <Server className="w-3.5 h-3.5 shrink-0" />
                      <span className="truncate">切换服务器与账号</span>
                    </button>
                  </div>
                </div>
              </nav>
            ) : null}
          </div>

          {/* 侧栏底部独立工具停靠区：点击展开/收起上方设置菜单（类 Windows 开始菜单开合逻辑） */}
          <div className="p-2.5 border-t border-[var(--stroke)]/70 space-y-1 shrink-0 z-20">
            {connected && authUser ? (
              <button
                type="button"
                ref={settingsButton}
                aria-expanded={!railCollapsed && settingsDrawerOpen}
                onKeyDown={(e) => {
                  if (railCollapsed || !settingsDrawerOpen) return;
                  if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    setSettingsDrawerOpen(false);
                  } else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
                    e.preventDefault();
                    const list = settingsList.current;
                    (list?.querySelector<HTMLButtonElement>('[aria-current="page"]') ??
                      list?.querySelector('button'))?.focus();
                  }
                }}
                aria-controls={railCollapsed ? undefined : 'settings-sidebar'}
                title={
                  railCollapsed
                    ? isAdminUser
                      ? '展开管理与设置'
                      : '展开个人偏好'
                    : settingsDrawerOpen
                      ? '收起设置菜单，返回主导航'
                      : isAdminUser
                        ? '展开管理与设置菜单'
                        : '展开个人偏好菜单'
                }
                onClick={() => {
                  if (railCollapsed) {
                    toggleRail();
                    setSettingsDrawerOpen(true);
                    if (!isSettingsRoute) {
                      navigate(isAdminUser ? '/admin' : '/preferences');
                    }
                    return;
                  }
                  if (settingsDrawerOpen) {
                    setSettingsDrawerOpen(false);
                  } else {
                    setSettingsDrawerOpen(true);
                    if (!isSettingsRoute) {
                      navigate(isAdminUser ? '/admin' : '/preferences');
                    }
                  }
                }}
                className={[
                  'w-full flex items-center justify-between gap-2 px-3 py-2 rounded-2xl text-[13px] font-medium transition-all cursor-pointer',
                  railCollapsed ? 'justify-center px-0' : '',
                  settingsDrawerOpen || isSettingsRoute
                    ? 'bg-[rgba(var(--accent-rgb),0.18)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.35)]'
                    : 'text-[var(--text-dim)] hover:text-white hover:bg-white/[0.06] border border-transparent',
                ].join(' ')}
              >
                <span className="inline-flex items-center gap-3 min-w-0">
                  <Settings className="w-[17px] h-[17px] shrink-0" />
                  {!railCollapsed ? (
                    <span className="truncate">{isAdminUser ? '管理与设置' : '个人偏好'}</span>
                  ) : null}
                </span>
                {!railCollapsed ? (
                  <ChevronUp
                    className={[
                      'w-3.5 h-3.5 shrink-0 transition-transform duration-200',
                      settingsDrawerOpen ? 'rotate-180' : '',
                    ].join(' ')}
                  />
                ) : null}
              </button>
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
            className="sticky top-0 z-40 px-2.5 max-[360px]:px-1 sm:px-4 lg:px-7 py-3 flex items-center justify-between gap-1.5 max-[360px]:gap-1 sm:gap-3 bg-[var(--bg-root)]/88 backdrop-blur-2xl border-b border-white/[0.08] shadow-[0_12px_36px_rgba(0,0,0,0.45)] tauri-drag-region"
          >
            {/* 左侧：全局后退/前进历史导航 + 三维智能搜索入口 */}
            <div className="tauri-no-drag flex items-center gap-1.5 sm:gap-2.5 flex-1 min-w-[82px] max-w-2xl">
              <div className="inline-flex items-center p-0.5 rounded-full glass-bar edge-light-subtle edge-light shrink-0">
                <button
                  type="button"
                  disabled={!canStepBack}
                  onClick={handleNavBack}
                  title="返回上一页 (Alt+←)"
                  aria-label="返回上一页"
                  className={[
                    'w-8 h-8 rounded-full flex items-center justify-center transition-colors',
                    canStepBack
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
                className="flex-1 min-w-[84px] overflow-hidden max-w-xl h-9 sm:h-10 px-2.5 sm:px-3.5 rounded-full bg-[var(--bg-root)]/88 backdrop-blur-2xl border border-white/[0.12] shadow-[0_12px_36px_rgba(0,0,0,0.55)] edge-light-subtle flex items-center justify-between gap-2 sm:gap-3 text-left text-[13px] text-[var(--text-dim)] hover:text-white transition-colors cursor-pointer"
              >
                <span className="inline-flex items-center gap-1.5 sm:gap-2.5 min-w-0">
                  <Search className="w-4 h-4 text-[var(--ink)] shrink-0" />
                  <span className="md:hidden truncate">搜索片名、演员…</span>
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
              {!bossMode && (
                <button
                  type="button"
                  onClick={() => {
                    tonight.closeDrawer();
                    setPaletteMenuOpen(false);
                    setAccountMenuOpen(false);
                    setWritingMenuOpen(false);
                    if (location.pathname.startsWith('/feedback')) {
                      navigate('/feedback');
                    } else {
                      const from = location.pathname;
                      navigate(`/feedback?from=${encodeURIComponent(from)}`);
                    }
                  }}
                  title="反馈问题并自动附带脱敏运行日志"
                  aria-label="问题反馈"
                  className={[
                    'inline-flex items-center gap-1.5 h-9 px-2.5 sm:px-3 rounded-full text-xs font-medium transition-colors cursor-pointer shrink-0',
                    location.pathname.startsWith('/feedback')
                      ? 'bg-[rgba(var(--accent-rgb),0.22)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)]'
                      : 'glass-capsule text-white/80 hover:text-white',
                  ].join(' ')}
                >
                  <MessageSquarePlus className="w-3.5 h-3.5 shrink-0" />
                  <span className="hidden sm:inline">反馈</span>
                </button>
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
        <main
          className={
            isImmersiveRoute
              ? 'flex-1 min-w-0'
              : location.pathname === '/shorts'
                ? 'flex-1 min-w-0 px-4 md:px-7 pb-2 overflow-hidden'
                : 'flex-1 min-w-0 px-4 md:px-7 pb-24 md:pb-12'
          }
        >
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
                const active = isActive
                  || (to === '/radar' && (location.pathname.startsWith('/radar') || location.pathname.startsWith('/downloads') || location.pathname === '/library/picks'));
                return [
                  'flex flex-col items-center justify-center gap-0.5 px-2.5 py-1 rounded-full text-[10px] font-medium transition-colors',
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
      <GlobalConfirmHost />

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
