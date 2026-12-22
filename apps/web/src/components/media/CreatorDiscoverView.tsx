import { CreatorDownload } from '@/components/downloads/RadarDownload';
import { CreatorSourceNotice } from '@/components/SiteRepairLink';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { PublicSources, SourceReportList } from './DiscoverySources';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bell,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  EyeOff,
  Magnet,
  Plug,
  RefreshCw,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { resourceLabel } from '@/components/downloads/SaveResource';
import { copyToClipboard } from '@/utils/clipboard';
import {
  dismissDiscoveredCreatorV1,
  fetchCreatorDiscoverSourcesV1,
  fetchCreatorDiscoverV1,
  refreshCreatorDiscoverV1,
  subscribeDiscoveredCreatorV1,
  keepCreatorClue,
  sniffDiscoveredCreatorV1,
  type CreatorSniffItem,
  type CreatorSniffResponse,
  type CreatorDiscoverProfile,
} from '@/api/averaV1';
import {
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { IndependentFeed, Pin } from './IndependentFeed';
import { useApp } from '@/state/appStore';

export type CreatorDiscoverMode = 'recommended' | 'recent' | 'following';

export interface CreatorDiscoverQueryParams {
  mode: CreatorDiscoverMode;
  scope: 'unowned' | 'owned' | 'all';
  category: string;
  style: string;
  source: string;
  q: string;
  limit: number;
  offset: number;
}

interface CreatorDiscoverViewProps {
  isAdmin: boolean;
  onOpenOwnedCreator?: (creatorId: number) => void;
  externalSearch?: string;
  discoverMode?: CreatorDiscoverMode;
  availableModes?: readonly CreatorDiscoverMode[];
  onDiscoverModeChange?: (mode: CreatorDiscoverMode) => void;
  fetchDiscover?: (
    params: CreatorDiscoverQueryParams,
  ) => ReturnType<typeof fetchCreatorDiscoverV1>;
}

const MODE_META: ReadonlyArray<{ key: CreatorDiscoverMode; label: string }> = [
  { key: 'recommended', label: '推荐' },
  { key: 'recent', label: '最近' },
  { key: 'following', label: '已关注' },
];

type DiscoverProfileCompat = CreatorDiscoverProfile & {
  pin_key?: string;
  pinned?: boolean;
  source_kind?: string;
  profile_label?: string;
  display_bio?: string;
  display_platform?: string;
  trend_badge?: string;
};

function formatRefreshStamp(raw?: string): string {
  const s = String(raw || '').trim();
  if (!s) return '';
  const m = s.match(/(\d{2}-\d{2})[T\s](\d{2}:\d{2})/);
  return m ? `${m[1]} ${m[2]}` : s.slice(0, 16);
}

const PAGE_SIZE = 36;

const LEGACY_CURATED_LABELS = new Set(['站内精选', '精选底库', '精选发现', '站外精选', '内置资料', '基础参考']);

function normalizeCompare(text: string): string {
  return text
    .replace(/[\s·•\-_:：/|,，。、「」『』【】()（）#]+/g, '')
    .trim()
    .toLowerCase();
}

function resolveCleanPlatform(c: DiscoverProfileCompat): string {
  const raw = (c.display_platform || c.platform || '').trim();
  if (!raw || LEGACY_CURATED_LABELS.has(raw)) return '';
  return raw;
}

function resolveSourceOptionLabel(opt: { key: string; label: string; kind?: string }): string {
  const kind = (opt.kind || opt.key || '').trim().toLowerCase();
  if (kind === 'live_trend') return '近期动态';
  if (kind === 'curated') return '默认推荐';
  const raw = (opt.label || '').trim();
  if (!raw || LEGACY_CURATED_LABELS.has(raw)) {
    return opt.key === 'all' ? '全部来源' : '默认推荐';
  }
  return raw;
}

function getSearchTerms(c: CreatorDiscoverProfile): string[] {
  const raw =
    c.search_keywords && c.search_keywords.length > 0
      ? c.search_keywords
      : [c.canonical_name, ...(c.aliases || [])];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const entry of raw) {
    const t = String(entry || '').trim();
    if (!t) continue;
    const key = t.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(t);
    if (out.length >= 3) break;
  }
  return out;
}

function friendlyActionError(err: unknown, fallback: string): string {
  const msg = err instanceof Error ? err.message : '';
  if (/401|403|forbidden|unauthorized|无权限|权限不足/i.test(msg)) {
    return '当前账号没有执行该操作的权限';
  }
  if (/timeout|timed out|network|failed to fetch|abort|502|503|504/i.test(msg)) {
    return '网络异常或服务暂未响应，请稍后重试';
  }
  return fallback;
}

export function CreatorDiscoverView(props:CreatorDiscoverViewProps) {
  const {authUser}=useApp();
  const viewer=String(authUser?.id ?? 'guest')+':'+authUser?.role;
  if(props.fetchDiscover || props.discoverMode || props.onOpenOwnedCreator) return <CreatorBoard {...props}/>;
  return <IndependentFeed key={viewer} admin={props.isAdmin} viewer={viewer}>
    {(group, initial)=><CreatorBoard key={group+initial} {...props} group={group} initial={initial}/>}
  </IndependentFeed>;
}

const CreatorBoard: React.FC<CreatorDiscoverViewProps & {group?:string;initial?:string}> = ({
  group, initial,
  isAdmin,
  onOpenOwnedCreator,
  externalSearch = '',
  discoverMode,
  availableModes,
  onDiscoverModeChange,
  fetchDiscover,
}) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, authUser, openLightbox } = useApp();

  const authKey = authUser ? `${authUser.id ?? 'user'}:${authUser.role ?? ''}` : 'guest';
  const actionGenRef = useRef(0);

  const [localMode, setLocalMode] = useState<CreatorDiscoverMode>('recommended');
  const visibleModes = useMemo(() => {
    if (!availableModes || availableModes.length === 0 || !onDiscoverModeChange) {
      return MODE_META;
    }
    const allowed = new Set<CreatorDiscoverMode>(availableModes);
    const filtered = MODE_META.filter((m) => allowed.has(m.key));
    return filtered.length > 0 ? filtered : MODE_META.filter((m) => m.key === 'recommended');
  }, [availableModes, onDiscoverModeChange]);

  const activeMode: CreatorDiscoverMode =
    discoverMode && visibleModes.some((m) => m.key === discoverMode)
      ? discoverMode
      : localMode;
  const canFetchMode = visibleModes.some(m => m.key === activeMode);

  const [scope, setScope] = useState<'unowned' | 'owned' | 'all'>(initial?'all':'unowned');
  const [category, setCategory] = useState<string>('all');
  const [style, setStyle] = useState<string>('');
  const [source, setSource] = useState<string>('all');
  const [localQ, setLocalQ] = useState<string>(initial||'');
  const [limit, setLimit] = useState<number>(PAGE_SIZE);
  const [filtersOpen, setFiltersOpen] = useState<boolean>(false);
  const [bioExpanded, setBioExpanded] = useState<boolean>(false);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [busyKeys, setBusyKeys] = useState<ReadonlySet<string>>(() => new Set());
  const [activeProfile, setActiveProfile] = useState<DiscoverProfileCompat | null>(null);
  const [failedUrls, setFailedUrls] = useState<ReadonlySet<string>>(() => new Set());

  const [sniffModal, setSniffModal] = useState<{
    creatorName: string;
    loading: boolean;
    data: CreatorSniffResponse | null;
    error: string;
  } | null>(null);
  const [clueStates, setClueStates] = useState<Record<string, string>>({});
  const clueGenRef = useRef(0), clueBusyRef = useRef(new Set<string>());
  useEffect(() => { clueGenRef.current += 1; clueBusyRef.current.clear(); setClueStates({}); }, [authUser, sniffModal?.creatorName, !sniffModal]);
  useEffect(() => () => { clueGenRef.current += 1; clueBusyRef.current.clear(); }, []);
  const isClueItem = (it: CreatorSniffItem) => /^(magnet:|ed2k:)/i.test(String(it.uri || '').trim()) && /^(|magnet|ed2k)$/i.test(String(it.protocol || it.kind || '').trim());
  const clueLabels: Record<string, string> = { pending: '保存中…', wanted: '已想看', owned: '已入库', ignored: '已忽略', deferred: '已延后', shared: '已保留' };
  const handleKeepClue = async (it: CreatorSniffItem) => {
    const uri = String(it.uri || '').trim();
    if (!isClueItem(it) || clueBusyRef.current.has(uri) || clueStates[uri]) return;
    const gen = clueGenRef.current;
    clueBusyRef.current.add(uri);
    setClueStates((p) => ({ ...p, [uri]: 'pending' }));
    try {
      const res = await keepCreatorClue(it);
      if (clueGenRef.current !== gen) return;
      setClueStates((p) => ({ ...p, [uri]: res.state || 'wanted' }));
      pushToast(res.message || '已保留线索', res.state === 'wanted' || res.state === 'shared' ? 'accent' : 'info');
      for (const queryKey of [['v1-pool-items'], ['v1-pool-channels'], ['radar', 'feed']]) void qc.invalidateQueries({ queryKey });
    } catch {
      if (clueGenRef.current !== gen) return;
      setClueStates((p) => { const n = { ...p }; delete n[uri]; return n; });
      pushToast('保留线索失败，请稍后重试', 'danger');
    } finally { if (clueGenRef.current === gen) clueBusyRef.current.delete(uri); }
  };


  const job = useRef(0);
  const closeStudioSearch = () => {
    job.current += 1;
    setSniffModal(null);
  };
  useEffect(() => { closeStudioSearch(); return () => { job.current += 1; }; }, [authKey]);

  const [publicSources, setPublicSources] = useState(['sukebei']);
  const handleSniff = async (c: Pick<CreatorDiscoverProfile, 'canonical_name'> & Partial<CreatorDiscoverProfile>) => {

    if (!isAdmin || !c.canonical_name.trim()) return;
    const generation = ++job.current;
    setSniffModal({ creatorName: c.display_name || c.canonical_name, loading: true, data: null, error: '' });
    try {
      const res = await sniffDiscoveredCreatorV1({
        name: c.canonical_name,
        public_sources: publicSources,
        aliases: c.aliases,
        handles: c.handles,
        limit: 20,
      });
      if (generation !== job.current) return;
      setSniffModal({ creatorName: c.display_name || c.canonical_name, loading: false, data: res, error: '' });
    } catch (e) {
      if (generation !== job.current) return;
      setSniffModal({
        creatorName: c.display_name || c.canonical_name,
        loading: false,
        data: null,
        error: friendlyActionError(e, '暂时未找到资源，可稍后重试或复制搜词。'),
      });
    }
  };

  const effectiveQ = (localQ || externalSearch).trim();

  // 账号退出或切换时清理模态框、在途状态与图片失败记录
  useEffect(() => {
    actionGenRef.current += 1;
    setActiveProfile(null);
    setBioExpanded(false);
    setBusyKeys(new Set());
    setRefreshing(false);
    setFailedUrls(new Set());
  }, [authKey]);

  useEffect(() => {
    setBioExpanded(false);
  }, [activeProfile?.canonical_key, activeProfile?.canonical_name]);

  useEffect(() => () => {
    actionGenRef.current += 1;
  }, []);

  // 按 Esc 关闭档案弹窗
  useEffect(() => {
    if (!activeProfile) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setActiveProfile(null);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeProfile]);

  // Reset pagination whenever mode or filters change
  useEffect(() => {
    setLimit(PAGE_SIZE);
  }, [activeMode, scope, category, style, source, effectiveQ]);

  const { data, isLoading, isError, refetch, dataUpdatedAt } = useQuery({
    queryKey: ['v1-creator-discover', authKey, activeMode, scope, category, style, source, effectiveQ, limit, group],
    enabled: canFetchMode,
    queryFn: () =>
      fetchDiscover
        ? fetchDiscover({
            mode: activeMode,
            scope,
            category,
            style,
            source,
            q: effectiveQ,
            limit,
            offset: 0,
          })
        : fetchCreatorDiscoverV1({
            mode: activeMode, scope,
            category: group==='cn_studio'?'cn_studio':category==='all' && group?'people':category,
            style,
            source,
            q: effectiveQ,
            limit,
            offset: 0,
          }),
    staleTime: 30_000,
    placeholderData: (prev, prior) =>
      prior?.queryKey[1] === authKey &&
      prior.queryKey[2] === activeMode &&
      prior.queryKey[3] === scope &&
      prior.queryKey[4] === category &&
      prior.queryKey[5] === style &&
      prior.queryKey[6] === source &&
      prior.queryKey[7] === effectiveQ
        ? prev
        : undefined,
  });

  const { data: sourcesInfo, refetch: refetchSources } = useQuery({
    queryKey: ['v1-creator-discover-sources', authKey],
    queryFn: fetchCreatorDiscoverSourcesV1,
    staleTime: 60_000,
  });

  // Keep gentle auto-refresh when server reports background warming
  useEffect(() => {
    if (!data?.visuals_warming || !canFetchMode) return;
    const tid = window.setTimeout(() => {
      void refetch();
    }, 3500);
    return () => window.clearTimeout(tid);
  }, [data?.visuals_warming, dataUpdatedAt, refetch, canFetchMode]);

  const items: DiscoverProfileCompat[] = (data?.items ?? []) as DiscoverProfileCompat[];
  const categories = data?.categories ?? [
    { key: 'all', label: '全部分类' },
    { key: 'onlyfans', label: 'OnlyFans' },
    { key: 'twitter_creator', label: '推特女菩萨' },
    { key: 'cn_selfie', label: '国产网黄自拍' },
    { key: 'cn_studio', label: '热门厂牌' },
  ];
  const styles = data?.styles ?? [];
  const sourceOpts = data?.sources ?? [];
  const pluginCount = sourcesInfo?.registered_plugins?.length ?? 0;

  const activeFilterCount =
    (scope !== 'unowned' ? 1 : 0) +
    (category !== 'all' ? 1 : 0) +
    (style ? 1 : 0) +
    (source !== 'all' ? 1 : 0);

  const resetFilters = () => {
    setScope('unowned');
    setCategory('all');
    setStyle('');
    setSource('all');
  };

  const currentProfile = useMemo<DiscoverProfileCompat | null>(() => {
    if (!activeProfile) return null;
    const targetKey = activeProfile.canonical_key || activeProfile.canonical_name;
    return items.find((it) => (it.canonical_key || it.canonical_name) === targetKey) || activeProfile;
  }, [activeProfile, items]);

  const markImageFailed = (url: string) => {
    if (!url) return;
    setFailedUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  const resolveAvatarUrl = (c: CreatorDiscoverProfile): string => {
    const trimmed = String(c.avatar_url || '').trim();
    if (!trimmed) return '';
    const resolved = transport.resolveMediaUrl(trimmed);
    return resolved && !failedUrls.has(resolved) ? resolved : '';
  };

  const resolveWorkPreviews = (c: CreatorDiscoverProfile, avatarUrl = ''): string[] => {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const raw of c.preview_images || []) {
      const trimmed = String(raw || '').trim();
      if (!trimmed) continue;
      const resolved = transport.resolveMediaUrl(trimmed);
      if (!resolved || seen.has(resolved) || failedUrls.has(resolved)) continue;
      if (avatarUrl && resolved === avatarUrl) continue;
      seen.add(resolved);
      out.push(resolved);
      if (out.length >= 3) break;
    }
    return out;
  };

  const openOwnedWorks = (cid: number) => {
    if (onOpenOwnedCreator) {
      onOpenOwnedCreator(cid);
    } else {
      navigate(`/library?ct=cn_selfie&creator=${cid}`);
    }
  };

  const handleCopyKeywords = async (c: CreatorDiscoverProfile) => {
    const terms = getSearchTerms(c).join(' / ');
    if (!terms) return;
    const ok = await copyToClipboard(terms);
    pushToast(ok ? `已复制搜词：${terms}` : '复制失败，请手动复制', ok ? 'accent' : 'danger');
  };

  const handleSubscribe = async (c: DiscoverProfileCompat) => {
    if (!isAdmin) {
      pushToast('当前账号没有追更管理权限', 'info');
      return;
    }
    const k = `sub-${c.canonical_key || c.canonical_name}`;
    if (busyKeys.has(k)) return;
    const gen = actionGenRef.current;
    setBusyKeys((prev) => new Set(prev).add(k));
    try {
      const res = await subscribeDiscoveredCreatorV1({
        canonical_name: c.canonical_name,
        display_name: c.display_name,
        kind: c.kind,
        platform: c.platform,
        aliases: c.aliases,
        handles: c.handles,
        bio: c.bio,
        subscribed: !c.subscribed,
      });
      if (actionGenRef.current !== gen) return;
      const labelName = c.display_name || c.canonical_name;
      pushToast(
        res.subscribed ? `已追更「${labelName}」` : `已取消追更「${labelName}」`,
        res.subscribed ? 'accent' : 'info',
      );
      setActiveProfile((prev) =>
        prev && (prev.canonical_key || prev.canonical_name) === (c.canonical_key || c.canonical_name)
          ? { ...prev, subscribed: res.subscribed, creator_id: res.creator_id || prev.creator_id }
          : prev,
      );
      void qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
      void qc.invalidateQueries({ queryKey: ['v1-creator-subscriptions'] });
    } catch (e) {
      if (actionGenRef.current !== gen) return;
      pushToast(friendlyActionError(e, '追更操作未能完成，请稍后重试'), 'danger');
    } finally {
      if (actionGenRef.current === gen) {
        setBusyKeys((prev) => {
          if (!prev.has(k)) return prev;
          const next = new Set(prev);
          next.delete(k);
          return next;
        });
      }
    }
  };

  const handleDismiss = async (c: DiscoverProfileCompat) => {
    if (!isAdmin) {
      pushToast('当前账号没有隐藏推荐的权限', 'info');
      return;
    }
    const ck = c.canonical_key || c.canonical_name;
    const k = `dismiss-${ck}`;
    if (busyKeys.has(k)) return;
    const gen = actionGenRef.current;
    setBusyKeys((prev) => new Set(prev).add(k));
    try {
      await dismissDiscoveredCreatorV1(ck, true);
      if (actionGenRef.current !== gen) return;
      pushToast(`已隐藏「${c.display_name || c.canonical_name}」，后续不再显示`, 'info');
      setActiveProfile((prev) =>
        prev && (prev.canonical_key || prev.canonical_name) === ck ? null : prev,
      );
      void qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
    } catch (e) {
      if (actionGenRef.current !== gen) return;
      pushToast(friendlyActionError(e, '隐藏操作未能完成，请稍后重试'), 'danger');
    } finally {
      if (actionGenRef.current === gen) {
        setBusyKeys((prev) => {
          if (!prev.has(k)) return prev;
          const next = new Set(prev);
          next.delete(k);
          return next;
        });
      }
    }
  };

  const handleRefreshBoard = async () => {
    if (!isAdmin || refreshing) return;
    const gen = actionGenRef.current;
    setRefreshing(true);
    try {
      const res = await refreshCreatorDiscoverV1({ warm_visuals: true, visual_limit: 18 });
      if (actionGenRef.current !== gen) return;
      setFailedUrls(new Set());
      const parts: string[] = [];
      if (res.ingested > 0) {
        parts.push(
          res.plugins_run > 0
            ? `已同步实时热榜与 ${res.plugins_run} 个榜单插件（更新 ${res.ingested} 位创作者）`
            : `已同步近期发布（更新 ${res.ingested} 位创作者）`,
        );
      } else if (res.plugins_run > 0) {
        parts.push(`已同步 ${res.plugins_run} 个榜单插件`);
      }
      if (res.visuals_queued > 0) parts.push(`后台更新 ${res.visuals_queued} 位资料图`);
      pushToast(parts.length > 0 ? parts.join(' · ') : '热榜已是最新状态', 'accent');
      await Promise.all([refetch(), refetchSources()]);
    } catch (e) {
      if (actionGenRef.current !== gen) return;
      pushToast(friendlyActionError(e, '同步榜单未能完成，请稍后重试'), 'danger');
    } finally {
      if (actionGenRef.current === gen) setRefreshing(false);
    }
  };

  const activeDisplayName = currentProfile
    ? (currentProfile.display_name || currentProfile.canonical_name || '').trim() || '未命名创作者'
    : '';
  const activeAvatarUrl = currentProfile ? resolveAvatarUrl(currentProfile) : '';
  const activePreviews = currentProfile ? resolveWorkPreviews(currentProfile, activeAvatarUrl) : [];
  const activeBio = currentProfile ? (currentProfile.display_bio || currentProfile.bio || '').trim() : '';
  const activePlatform = currentProfile ? resolveCleanPlatform(currentProfile) : '';
  const activeAliases = currentProfile
    ? (currentProfile.aliases || [])
        .map((a) => String(a || '').trim())
        .filter((a) => a && normalizeCompare(a) !== normalizeCompare(activeDisplayName))
    : [];
  const activeTerms = currentProfile ? getSearchTerms(currentProfile) : [];
  const activeSubBusy = currentProfile
    ? busyKeys.has(`sub-${currentProfile.canonical_key || currentProfile.canonical_name}`)
    : false;
  const activeDismissBusy = currentProfile
    ? busyKeys.has(`dismiss-${currentProfile.canonical_key || currentProfile.canonical_name}`)
    : false;
  const isLongActiveBio = activeBio.length > 120;

  return (
    <div className="space-y-4">
      {/* 顶层简化栏：搜索、推荐／最近／已关注、筛选（配置收进筛选二级） */}
      <div className="glass-card edge-light p-3 sm:p-3.5 space-y-3">
        <div className="flex flex-col md:flex-row md:items-center gap-2.5">
          {/* 搜索 */}
          <div className="flex items-center gap-1.5 flex-1 min-w-0">
            <div className="relative flex-1 min-w-0">
              <Search className="w-3.5 h-3.5 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                value={localQ}
                onChange={(e) => setLocalQ(e.target.value)}
                placeholder="搜索创作者或艺名"
                maxLength={80}
                className="w-full pl-8 pr-7 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--accent)]"
              />
              {localQ ? (
                <button
                  type="button"
                  aria-label="清空搜索"
                  onClick={() => setLocalQ('')}
                  className="absolute right-2 top-1/2 -translate-y-1/2 p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer"
                >
                  <X className="w-3 h-3" />
                </button>
              ) : null}
            </div>
            {isAdmin ? (
              <div className="shrink-0">
                <GlassCapsule
                  size="sm"
                  disabled={!effectiveQ || effectiveQ.length > 80}
                  onClick={() => void handleSniff({ canonical_name: effectiveQ })}
                >
                  搜片源
                </GlassCapsule>
              </div>
            ) : null}
          </div>

          {/* 排序模式（仅展示具备真实数据能力的模式） + 筛选开关 */}
          <div className="flex flex-wrap items-center justify-between md:justify-end gap-2 shrink-0">
            <div className="flex flex-wrap items-center gap-1 p-1 rounded-full glass-bar edge-light-subtle max-w-full">
              {visibleModes.map((m) => (
                <GlassCapsule
                  key={m.key}
                  size="sm"
                  active={activeMode === m.key}
                  onClick={() => {
                    if (m.key !== activeMode) {
                      setLocalMode(m.key);
                      if (m.key === 'following') setScope('all');
                      else if (activeMode === 'following') setScope('unowned');
                      onDiscoverModeChange?.(m.key);
                    }
                  }}
                >
                  {m.label}
                </GlassCapsule>
              ))}
            </div>

            <GlassCapsule
              size="sm"
              active={filtersOpen || activeFilterCount > 0}
              onClick={() => setFiltersOpen((prev) => !prev)}
            >
              <SlidersHorizontal className="w-3.5 h-3.5 shrink-0" />
              筛选
              {activeFilterCount > 0 ? (
                <span className="tabular-nums opacity-90">({activeFilterCount})</span>
              ) : null}
            </GlassCapsule>
          </div>
        </div>

        {/* 筛选收起时，仅在存在非默认条件时展示可一键移除的摘要标签 */}
        {!filtersOpen && activeFilterCount > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t border-white/[0.06] text-[11px]">
            {scope !== 'unowned' ? (
              <button
                type="button"
                onClick={() => setScope('unowned')}
                className="px-2.5 py-0.5 rounded-full bg-white/[0.08] text-white/90 border border-[var(--stroke)] inline-flex items-center gap-1 cursor-pointer hover:bg-white/[0.14]"
              >
                {scope === 'owned' ? '已入库' : '全部收录'} <X className="w-3 h-3 shrink-0" />
              </button>
            ) : null}
            {category !== 'all' ? (
              <button
                type="button"
                onClick={() => setCategory('all')}
                className="px-2.5 py-0.5 rounded-full bg-white/[0.08] text-white/90 border border-[var(--stroke)] inline-flex items-center gap-1 cursor-pointer hover:bg-white/[0.14]"
              >
                {categories.find((cat) => cat.key === category)?.label || category}
                <X className="w-3 h-3 shrink-0" />
              </button>
            ) : null}
            {style ? (
              <button
                type="button"
                onClick={() => setStyle('')}
                className="px-2.5 py-0.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] font-semibold inline-flex items-center gap-1 cursor-pointer"
              >
                #{style} <X className="w-3 h-3 shrink-0" />
              </button>
            ) : null}
            {source !== 'all' ? (
              <button
                type="button"
                onClick={() => setSource('all')}
                className="px-2.5 py-0.5 rounded-full bg-white/[0.08] text-white/90 border border-[var(--stroke)] inline-flex items-center gap-1 cursor-pointer hover:bg-white/[0.14] max-w-[14rem] truncate"
              >
                {resolveSourceOptionLabel(
                  sourceOpts.find((so) => so.key === source) || { key: source, label: source },
                )}
                <X className="w-3 h-3 shrink-0" />
              </button>
            ) : null}
            <button
              type="button"
              onClick={resetFilters}
              className="px-2 py-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              重置
            </button>
          </div>
        ) : null}

        {/* 筛选与高级配置二级面板 */}
        {filtersOpen ? (
          <div className="pt-3 border-t border-white/[0.06] space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-[var(--text-faint)] mr-0.5">收录：</span>
                <GlassCapsule
                  size="sm"
                  active={scope === 'unowned'}
                  onClick={() => setScope('unowned')}
                >
                  未收录
                  {data ? <span className="tabular-nums opacity-80">({data.unowned_total})</span> : null}
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={scope === 'owned'}
                  onClick={() => setScope('owned')}
                >
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-300 shrink-0" />
                  已入库
                  {data ? <span className="tabular-nums opacity-80">({data.owned_total})</span> : null}
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  active={scope === 'all'}
                  onClick={() => setScope('all')}
                >
                  全部
                  {data ? (
                    <span className="tabular-nums opacity-80">({data.owned_total + data.unowned_total})</span>
                  ) : null}
                </GlassCapsule>
              </div>
              {activeFilterCount > 0 ? (
                <button
                  type="button"
                  onClick={resetFilters}
                  className="text-[11px] text-[var(--text-dim)] hover:text-white cursor-pointer"
                >
                  重置筛选
                </button>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-[var(--text-faint)] mr-0.5">分类：</span>
              {categories.filter(cat => !group || (group==='cn_studio'?cat.key==='all':cat.key!=='cn_studio')).map((cat) => (
                <GlassCapsule
                  key={cat.key}
                  size="sm"
                  active={category === cat.key}
                  onClick={() => setCategory(cat.key)}
                >
                  {cat.label}
                </GlassCapsule>
              ))}
            </div>

            {styles.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className="text-[var(--text-faint)] mr-0.5">风格：</span>
                {style ? (
                  <button
                    type="button"
                    onClick={() => setStyle('')}
                    className="px-2.5 py-0.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] font-semibold inline-flex items-center gap-1 cursor-pointer"
                  >
                    {style} <X className="w-3 h-3" />
                  </button>
                ) : null}
                {styles
                  .filter((s) => s !== style)
                  .slice(0, 12)
                  .map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => setStyle(s)}
                      className="px-2.5 py-0.5 rounded-full bg-white/[0.05] hover:bg-white/[0.12] border border-[var(--stroke)] text-white/80 cursor-pointer transition-colors"
                    >
                      {s}
                    </button>
                  ))}
              </div>
            ) : null}

            {sourceOpts.length > 1 ? (
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className="text-[var(--text-faint)] mr-0.5">来源：</span>
                {sourceOpts.map((so) => (
                  <button
                    key={so.key}
                    type="button"
                    onClick={() => setSource(so.key)}
                    className={[
                      'px-2.5 py-0.5 rounded-full border cursor-pointer transition-colors max-w-[14rem] truncate',
                      source === so.key
                        ? 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.45)] font-semibold'
                        : 'bg-white/[0.04] text-white/75 border-[var(--stroke)] hover:bg-white/[0.10]',
                    ].join(' ')}
                    title={resolveSourceOptionLabel(so)}
                  >
                    {resolveSourceOptionLabel(so)} ({so.count})
                  </button>
                ))}
              </div>
            ) : null}

            {/* 高级与数据源配置 */}
            {isAdmin || sourcesInfo?.last_refresh_at || data?.visuals_warming ? (
              <div className="pt-2.5 border-t border-white/[0.06] flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
                  {isAdmin ? <span className="text-[var(--text-faint)]">高级</span> : null}
                  {sourcesInfo?.last_refresh_at ? (
                    <span className="tabular-nums">
                      更新于 {formatRefreshStamp(sourcesInfo.last_refresh_at)}
                    </span>
                  ) : null}
                  {data?.visuals_warming ? (
                    <span className="inline-flex items-center gap-1 text-[var(--gold)]">
                      <RefreshCw className="w-3 h-3 animate-spin shrink-0" /> 图片更新中
                    </span>
                  ) : null}
                </div>
                {isAdmin ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <CoverReview key={authKey} missing={items.filter(it => {
                      const ava = resolveAvatarUrl(it);
                      return !resolveWorkPreviews(it, ava).length && !ava;
                    })} />
                    <PublicSources value={publicSources} onChange={setPublicSources} />
                    <GlassCapsule
                      size="sm"
                      onClick={() => void handleRefreshBoard()}
                      disabled={refreshing}
                      title="刷新创作者列表与可用图片"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 text-[var(--ink)] shrink-0 ${refreshing ? 'animate-spin' : ''}`} />
                      {refreshing ? '刷新中…' : '刷新数据'}
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      onClick={() => navigate('/admin?tab=plugins')}
                      title="管理已接入的数据源"
                    >
                      <Plug className="w-3.5 h-3.5 text-violet-300 shrink-0" />
                      {pluginCount > 0 ? `数据源 (${pluginCount})` : '管理数据源'}
                    </GlassCapsule>
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}
      </div>

      {/* 创作者卡片墙 */}
      {isLoading && items.length === 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <SkeletonBlock key={i} className="h-72 rounded-3xl" />
          ))}
        </div>
      ) : isError ? (
        <EmptyGlassState
          title="创作者列表加载失败"
          desc="请检查与服务器的连接状态后重试。"
          action={<PrimaryCta size="sm" onClick={() => void refetch()}>重新加载</PrimaryCta>}
        />
      ) : items.length === 0 ? (
        <EmptyGlassState
          title={scope === 'owned' ? '暂无已入库的创作者' : '当前筛选条件下没有匹配的创作者'}
          desc={
            scope === 'owned'
              ? '可切换到「未收录」或「全部」查看更多创作者。'
              : '试试放宽筛选条件或更换搜索词。'
          }
          action={
            <GlassCapsule
              size="sm"
              onClick={() => {
                resetFilters();
                setLocalQ('');
              }}
            >
              重置筛选
            </GlassCapsule>
          }
        />
      ) : (
        <>
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4 items-start">
            {items.map((c) => {
              const cardKey = c.canonical_key || c.canonical_name;
              const isOwned = c.owned_count > 0;
              const avatarUrl = resolveAvatarUrl(c);
              const previews = resolveWorkPreviews(c, avatarUrl);
              const hasWorkVisual = previews.length > 0;
              const displayName = (c.display_name || c.canonical_name || '').trim() || '未命名创作者';
              const platformText = resolveCleanPlatform(c);
              const primaryHandle = (c.handles?.[0] || '').trim();
              const searchTerms = getSearchTerms(c);
              const subBusy = busyKeys.has(`sub-${cardKey}`);
              const dismissBusy = busyKeys.has(`dismiss-${cardKey}`);
              const showDismiss = isAdmin && !isOwned;
              const visibleAliases = (c.aliases || [])
                .map((a) => String(a || '').trim())
                .filter((a) => a && normalizeCompare(a) !== normalizeCompare(displayName))
                .slice(0, 2);
              const visibleTags = (c.style_tags || []).slice(0, 3);

              return (
                <article
                  key={cardKey}
                  className={[
                    'group rounded-3xl overflow-hidden flex flex-col transition-all shadow-lg bg-[var(--card)] border min-w-0',
                    hasWorkVisual ? 'md:row-span-3' : '',
                    isOwned
                      ? 'border-emerald-400/35 hover:border-emerald-400/70'
                      : 'border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)]',
                  ].join(' ')}
                >
                  {hasWorkVisual ? (
                    <>
                      {/* 优先作品预览图：多图主次分明，作品图不充当头像或误标本人 */}
                      <div
                        onClick={() => setActiveProfile(c)}
                        className="relative aspect-[4/3] bg-[var(--card-hi)] overflow-hidden cursor-pointer"
                      >
                        {previews.length >= 3 ? (
                          <div className="grid grid-cols-12 gap-0.5 w-full h-full">
                            <div className="col-span-7 h-full overflow-hidden">
                              <img
                                key={previews[0]}
                                src={previews[0]}
                                alt=""
                                loading="lazy"
                                onError={() => markImageFailed(previews[0])}
                                className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                              />
                            </div>
                            <div className="col-span-5 grid grid-rows-2 gap-0.5 h-full">
                              <div className="overflow-hidden">
                                <img
                                  key={previews[1]}
                                  src={previews[1]}
                                  alt=""
                                  loading="lazy"
                                  onError={() => markImageFailed(previews[1])}
                                  className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                                />
                              </div>
                              <div className="overflow-hidden">
                                <img
                                  key={previews[2]}
                                  src={previews[2]}
                                  alt=""
                                  loading="lazy"
                                  onError={() => markImageFailed(previews[2])}
                                  className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                                />
                              </div>
                            </div>
                          </div>
                        ) : previews.length === 2 ? (
                          <div className="grid grid-cols-12 gap-0.5 w-full h-full">
                            <div className="col-span-7 h-full overflow-hidden">
                              <img
                                key={previews[0]}
                                src={previews[0]}
                                alt=""
                                loading="lazy"
                                onError={() => markImageFailed(previews[0])}
                                className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                              />
                            </div>
                            <div className="col-span-5 h-full overflow-hidden">
                              <img
                                key={previews[1]}
                                src={previews[1]}
                                alt=""
                                loading="lazy"
                                onError={() => markImageFailed(previews[1])}
                                className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                              />
                            </div>
                          </div>
                        ) : (
                          <img
                            key={previews[0]}
                            src={previews[0]}
                            alt=""
                            loading="lazy"
                            onError={() => markImageFailed(previews[0])}
                            className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                          />
                        )}

                        <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/45 via-transparent to-black/20" />

                        {isOwned ? (
                          <div className="absolute top-2.5 left-2.5 z-10">
                            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/90 text-slate-950 shadow inline-flex items-center gap-1 tabular-nums">
                              <CheckCircle2 className="w-3 h-3 shrink-0" /> 已入库 · {c.owned_count} 部
                            </span>
                          </div>
                        ) : null}

                        {showDismiss ? (
                          <button
                            type="button"
                            aria-label="不感兴趣，隐藏此推荐"
                            title="不感兴趣，隐藏此推荐"
                            disabled={dismissBusy}
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleDismiss(c);
                            }}
                            className="absolute top-2.5 right-2.5 z-10 w-7 h-7 rounded-full bg-black/65 hover:bg-black/85 text-white/80 hover:text-white border border-white/15 sm:opacity-0 sm:group-hover:opacity-100 focus:opacity-100 transition-opacity flex items-center justify-center cursor-pointer disabled:opacity-50"
                          >
                            <EyeOff className="w-3.5 h-3.5" />
                          </button>
                        ) : null}
                      </div>

                      {/* 图下清晰人名、独立头像与精简信息 */}
                      <div className="px-4 pt-3 pb-2.5 space-y-2 min-w-0">
                        <div
                          onClick={() => setActiveProfile(c)}
                          className="flex items-start gap-2.5 min-w-0 cursor-pointer"
                        >
                          {avatarUrl ? (
                            <img
                              key={avatarUrl}
                              src={avatarUrl}
                              alt=""
                              loading="lazy"
                              onError={() => markImageFailed(avatarUrl)}
                              className="w-9 h-9 rounded-full object-cover object-top border border-[var(--stroke)] bg-[var(--card-hi)] shrink-0 mt-0.5"
                            />
                          ) : null}
                          <div className="space-y-0.5 min-w-0 flex-1">
                            <h3 className="text-sm font-bold text-white leading-snug line-clamp-2 break-words group-hover:text-[var(--ink)] transition-colors">
                              {displayName}
                            </h3>
                            {platformText || primaryHandle ? (
                              <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-[var(--text-dim)] min-w-0">
                                {platformText ? <span className="truncate max-w-full">{platformText}</span> : null}
                                {platformText && primaryHandle ? <span className="opacity-40">·</span> : null}
                                {primaryHandle ? (
                                  <span className="font-mono text-white/75 break-all line-clamp-1">{primaryHandle}</span>
                                ) : null}
                              </div>
                            ) : null}
                          </div>
                        </div>

                        {visibleTags.length > 0 ? (
                          <div className="flex flex-wrap gap-1.5">
                            {visibleTags.map((tg) => (
                              <button
                                key={tg}
                                type="button"
                                onClick={() => setStyle(tg === style ? '' : tg)}
                                className={[
                                  'px-2 py-0.5 rounded-full text-[11px] border cursor-pointer transition-colors max-w-full truncate',
                                  tg === style
                                    ? 'bg-[var(--accent)] text-[var(--on-accent)] border-transparent font-semibold'
                                    : 'bg-white/[0.05] text-white/80 border-[var(--stroke)] hover:bg-white/[0.12]',
                                ].join(' ')}
                              >
                                #{tg}
                              </button>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    </>
                  ) : (
                    /* 无作品预览图：其次展示独立头像，缺图/坏图时紧凑有序 */
                    <div className="px-4 pt-3.5 pb-2.5 space-y-2 min-w-0">
                      <div className="flex items-start justify-between gap-2 min-w-0">
                        <div
                          onClick={() => setActiveProfile(c)}
                          className="flex items-start gap-2.5 min-w-0 flex-1 cursor-pointer"
                        >
                          {avatarUrl ? (
                            <img
                              key={avatarUrl}
                              src={avatarUrl}
                              alt=""
                              loading="lazy"
                              onError={() => markImageFailed(avatarUrl)}
                              className="w-11 h-11 rounded-full object-cover object-top border border-[var(--stroke)] bg-[var(--card-hi)] shrink-0 mt-0.5"
                            />
                          ) : null}
                          <div className="space-y-1 min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                              <h3 className="text-[15px] font-bold text-white leading-snug line-clamp-2 break-words group-hover:text-[var(--ink)] transition-colors">
                                {displayName}
                              </h3>
                              {isOwned ? (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/20 text-emerald-200 border border-emerald-400/35 tabular-nums shrink-0">
                                  已入库 · {c.owned_count} 部
                                </span>
                              ) : null}
                            </div>
                            {platformText || primaryHandle || visibleAliases.length > 0 ? (
                              <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-[var(--text-dim)] min-w-0">
                                {platformText ? <span className="text-white/80">{platformText}</span> : null}
                                {primaryHandle ? (
                                  <>
                                    {platformText ? <span className="opacity-40">·</span> : null}
                                    <span className="font-mono text-white/75 break-all line-clamp-1">{primaryHandle}</span>
                                  </>
                                ) : null}
                                {visibleAliases.length > 0 ? (
                                  <>
                                    {platformText || primaryHandle ? <span className="opacity-40">·</span> : null}
                                    <span className="break-words line-clamp-1">{visibleAliases.join(' / ')}</span>
                                  </>
                                ) : null}
                              </div>
                            ) : null}
                          </div>
                        </div>
                        {showDismiss ? (
                          <button
                            type="button"
                            aria-label="不感兴趣，隐藏此推荐"
                            title="不感兴趣，隐藏此推荐"
                            disabled={dismissBusy}
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleDismiss(c);
                            }}
                            className="w-7 h-7 rounded-full bg-white/[0.06] hover:bg-white/[0.14] text-white/75 hover:text-white border border-white/15 shrink-0 flex items-center justify-center cursor-pointer disabled:opacity-50"
                          >
                            <EyeOff className="w-3.5 h-3.5" />
                          </button>
                        ) : null}
                      </div>

                      {visibleTags.length > 0 ? (
                        <div className="flex flex-wrap gap-1.5">
                          {visibleTags.map((tg) => (
                            <button
                              key={tg}
                              type="button"
                              onClick={() => setStyle(tg === style ? '' : tg)}
                              className={[
                                'px-2 py-0.5 rounded-full text-[11px] border cursor-pointer transition-colors max-w-full truncate',
                                tg === style
                                  ? 'bg-[var(--accent)] text-[var(--on-accent)] border-transparent font-semibold'
                                  : 'bg-white/[0.05] text-white/80 border-[var(--stroke)] hover:bg-white/[0.12]',
                              ].join(' ')}
                            >
                              #{tg}
                            </button>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  )}

                  {/* 底部必要主操作 */}
                  <div className="px-4 py-2.5 border-t border-white/[0.07] flex flex-wrap items-center justify-between gap-2 bg-black/20">
                    <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                      {group==='people' && c.pin_key && <Pin id={c.pin_key} saved={!!c.pinned}/>}
                      {isOwned && c.creator_id ? (
                        <button
                          type="button"
                          onClick={() => openOwnedWorks(c.creator_id!)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-400/40 text-emerald-200 text-xs font-semibold cursor-pointer transition-colors"
                        >
                          本地作品 ({c.owned_count}) <ExternalLink className="w-3 h-3 shrink-0" />
                        </button>
                      ) : null}
                      {isAdmin ? (
                        <GlassCapsule size="sm" onClick={() => void handleSniff(c)}>
                          <Magnet className="w-3 h-3 shrink-0" /> 搜片源
                        </GlassCapsule>
                      ) : !isOwned && searchTerms.length > 0 ? (
                        <GlassCapsule size="sm" onClick={() => void handleCopyKeywords(c)}>
                          <Copy className="w-3 h-3 shrink-0" /> 复制搜词
                        </GlassCapsule>
                      ) : null}
                      {isAdmin ? (
                        <GlassCapsule
                          size="sm"
                          active={Boolean(c.subscribed)}
                          disabled={subBusy}
                          title={c.subscribed ? '点击取消追更' : '加入追更'}
                          onClick={() => void handleSubscribe(c)}
                        >
                          {c.subscribed ? <Check className="w-3 h-3 shrink-0" /> : <Bell className="w-3 h-3 shrink-0" />}
                          {c.subscribed ? '已追更' : '追更'}
                        </GlassCapsule>
                      ) : null}
                    </div>
                    <button
                      type="button"
                      onClick={() => setActiveProfile(c)}
                      className="text-[11px] text-white/75 hover:text-white cursor-pointer py-1 shrink-0"
                    >
                      档案 →
                    </button>
                  </div>
                </article>
              );
            })}
          </div>

          {/* 分页加载更多 */}
          {data?.has_more ? (
            <div className="flex justify-center pt-2">
              <GlassCapsule
                size="md"
                edgeLight
                onClick={() => setLimit((prev) => prev + PAGE_SIZE)}
              >
                加载更多创作者（已显示 {items.length} / {data.total} 位）
              </GlassCapsule>
            </div>
          ) : null}
        </>
      )}

      {/* 创作者完整档案弹窗 */}
      {currentProfile ? (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 bg-black/78 backdrop-blur-md flex items-center justify-center p-3 sm:p-4"
          onClick={() => setActiveProfile(null)}
        >
          <div
            className="w-full max-w-2xl max-h-[88vh] overflow-y-auto rounded-3xl glass-bar edge-light p-4 sm:p-6 space-y-4 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3 min-w-0 flex-1">
                {activeAvatarUrl ? (
                  <button
                    type="button"
                    aria-label="放大头像"
                    onClick={() =>
                      openLightbox([{ url: activeAvatarUrl, title: activeDisplayName }], 0)
                    }
                    className="w-12 h-12 sm:w-14 sm:h-14 rounded-full overflow-hidden border border-[var(--stroke)] hover:border-[var(--ink)] bg-[var(--card-hi)] shrink-0 cursor-pointer"
                  >
                    <img
                      src={activeAvatarUrl}
                      alt=""
                      onError={() => markImageFailed(activeAvatarUrl)}
                      className="w-full h-full object-cover object-top"
                    />
                  </button>
                ) : null}
                <div className="space-y-1 min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-lg font-bold text-white leading-snug break-words">
                      {activeDisplayName}
                    </h3>
                    {currentProfile.owned_count > 0 ? (
                      <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/25 text-emerald-200 border border-emerald-400/40 shrink-0 tabular-nums">
                        已入库 · {currentProfile.owned_count} 部
                      </span>
                    ) : null}
                  </div>
                  {activePlatform || activeAliases.length > 0 || currentProfile.handles?.length ? (
                    <div className="text-xs text-[var(--text-dim)] flex flex-wrap items-center gap-x-2 gap-y-1">
                      {activePlatform ? <span>{activePlatform}</span> : null}
                      {activeAliases.length > 0 ? (
                        <>
                          {activePlatform ? <span className="opacity-40">·</span> : null}
                          <span className="break-words">别名：{activeAliases.join(' / ')}</span>
                        </>
                      ) : null}
                      {currentProfile.handles?.length ? (
                        <>
                          {activePlatform || activeAliases.length > 0 ? (
                            <span className="opacity-40">·</span>
                          ) : null}
                          <span className="font-mono text-white/85 break-all">{currentProfile.handles.join(' ')}</span>
                        </>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              </div>
              <button
                type="button"
                aria-label="关闭档案"
                onClick={() => setActiveProfile(null)}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* 优先展示作品预览图（加载失败自动剔除，不与独立头像混淆） */}
            {activePreviews.length > 0 ? (
              <div
                className={[
                  'grid gap-2.5',
                  activePreviews.length === 1
                    ? 'grid-cols-1 max-w-[15rem] mx-auto'
                    : activePreviews.length === 2
                      ? 'grid-cols-2'
                      : 'grid-cols-2 sm:grid-cols-3',
                ].join(' ')}
              >
                {activePreviews.map((url, idx) => (
                  <button
                    key={url}
                    type="button"
                    onClick={() =>
                      openLightbox(
                        activePreviews.map((u) => ({
                          url: u,
                          title: `${activeDisplayName} · 作品预览`,
                        })),
                        idx,
                      )
                    }
                    aria-label={`放大第 ${idx + 1} 张作品预览图`}
                    className="aspect-[3/4] rounded-2xl overflow-hidden bg-black/50 border border-white/15 hover:border-[var(--ink)] cursor-pointer group"
                  >
                    <img
                      src={url}
                      alt=""
                      onError={() => markImageFailed(url)}
                      className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                    />
                  </button>
                ))}
              </div>
            ) : null}

            {isAdmin && <CoverPicker key={currentProfile.canonical_key} owner={currentProfile.canonical_key} />}
            {currentProfile.recent_highlights && currentProfile.recent_highlights.length > 0 ? (
              <div className="space-y-1.5">
                <div className="text-xs font-semibold text-white/80">近期动态</div>
                <ul className="space-y-1 text-xs text-[var(--text-dim)] list-disc list-inside break-words">
                  {currentProfile.recent_highlights.slice(0, 2).map((h, i) => (
                    <li key={i} className="line-clamp-1">{h}</li>
                  ))}
                </ul>
              </div>
            ) : null}

            {currentProfile.signature_works && currentProfile.signature_works.length > 0 ? (
              <div className="text-xs text-[var(--text-dim)] leading-relaxed break-words">
                <span className="text-white/75 font-medium">代表作：</span>
                {currentProfile.signature_works.slice(0, 2).join(' · ')}
              </div>
            ) : null}

            {currentProfile.style_tags?.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {currentProfile.style_tags.map((t) => (
                  <span
                    key={t}
                    className="px-2.5 py-0.5 rounded-full text-xs bg-white/[0.07] text-white/90 border border-white/15"
                  >
                    #{t}
                  </span>
                ))}
              </div>
            ) : null}

            {activeBio ? (
              <div className="space-y-1">
                <p
                  className={[
                    'text-xs sm:text-sm text-white/80 leading-relaxed break-words',
                    isLongActiveBio && !bioExpanded ? 'line-clamp-3' : '',
                  ].join(' ')}
                >
                  {activeBio}
                </p>
                {isLongActiveBio ? (
                  <button
                    type="button"
                    onClick={() => setBioExpanded((prev) => !prev)}
                    className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    {bioExpanded ? '收起简介' : '展开简介'}
                  </button>
                ) : null}
              </div>
            ) : null}

            <div className="pt-3 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                {currentProfile.owned_count > 0 && currentProfile.creator_id ? (
                  <PrimaryCta
                    size="sm"
                    onClick={() => {
                      const cid = currentProfile.creator_id!;
                      setActiveProfile(null);
                      openOwnedWorks(cid);
                    }}
                  >
                    打开本地片库 ({currentProfile.owned_count} 部) <ExternalLink className="w-3.5 h-3.5 shrink-0" />
                  </PrimaryCta>
                ) : null}
                {isAdmin ? (
                  <GlassCapsule size="sm" onClick={() => void handleSniff(currentProfile)}>
                    <Magnet className="w-3.5 h-3.5 shrink-0" /> 搜片源
                  </GlassCapsule>
                ) : null}
                {activeTerms.length > 0 ? (
                  <GlassCapsule size="sm" onClick={() => void handleCopyKeywords(currentProfile)}>
                    <Copy className="w-3.5 h-3.5 shrink-0" /> 复制搜词
                  </GlassCapsule>
                ) : null}
                {isAdmin ? (
                  <GlassCapsule
                    size="sm"
                    active={Boolean(currentProfile.subscribed)}
                    disabled={activeSubBusy}
                    onClick={() => void handleSubscribe(currentProfile)}
                  >
                    {currentProfile.subscribed ? (
                      <Check className="w-3.5 h-3.5 shrink-0" />
                    ) : (
                      <Bell className="w-3.5 h-3.5 shrink-0" />
                    )}
                    {currentProfile.subscribed ? '已追更（点击取消）' : '追更'}
                  </GlassCapsule>
                ) : null}
              </div>
              {isAdmin && currentProfile.owned_count === 0 ? (
                <button
                  type="button"
                  disabled={activeDismissBusy}
                  onClick={() => void handleDismiss(currentProfile)}
                  className="text-xs text-[var(--text-dim)] hover:text-rose-300 inline-flex items-center gap-1 cursor-pointer disabled:opacity-50"
                >
                  <EyeOff className="w-3.5 h-3.5 shrink-0" /> 不感兴趣
                </button>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
      {/* 资源嗅探结果弹窗 */}
      {isAdmin && sniffModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => closeStudioSearch()}
        >
          <div
            className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-5 space-y-4 max-h-[82vh] flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <Magnet className="w-4 h-4 text-[var(--ink)] shrink-0" />
                <h3 className="text-sm font-bold text-white truncate">
                  搜片源 · {sniffModal.creatorName}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => closeStudioSearch()}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <SourceReportList rows={sniffModal.data?.source_report} />
            <CreatorSourceNotice failed={sniffModal.data?.failed_sources} hasItems={!!sniffModal.data?.items?.length}/>
            {sniffModal.loading ? (
              <div className="py-10 text-center text-xs text-[var(--text-dim)]">
                正在按艺名、别名与社交账号跨源检索可用资源…
              </div>
            ) : sniffModal.error ? (
              <div className="py-6 text-center text-xs text-rose-300">{sniffModal.error}</div>
            ) : (sniffModal.data?.items?.length ?? 0) === 0 ? (
              <div className="py-8 text-center space-y-2">
                <div className="text-xs text-white/85">暂未命中公开直连资源</div>
                <div className="text-[11px] text-[var(--text-dim)]">
                  {sniffModal.data?.note || '可先点击「复制搜词」或开启「追更」，待订阅源或热榜插件同步新资源后自动入池。'}
                </div>
              </div>
            ) : (
              <div className="overflow-y-auto space-y-2 pr-1">
                {(sniffModal.data?.items ?? []).map((it, idx) => (
                  <div
                    key={idx}
                    className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-3 text-xs"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="font-medium text-white truncate">
                        {resourceLabel(it.title, `资源 ${idx + 1}`)}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
                        {it.size_text ? <span>{it.size_text}</span> : null}
                        {it.source === 'saved' ? <span>已保存</span> : null}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {isClueItem(it) && <CreatorDownload item={it} />}
                      {isClueItem(it) && <button type="button" disabled={Boolean(clueStates[String(it.uri || '').trim()])} title="仅保留线索到我的待审池，不触发下载" onClick={() => void handleKeepClue(it)} className="cursor-pointer whitespace-nowrap rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-1 text-[11px] font-medium text-[var(--ink)] hover:border-[var(--stroke-hi)] disabled:cursor-not-allowed disabled:opacity-60">{clueLabels[clueStates[String(it.uri || '').trim()]] || '想看'}</button>}
                      <GlassCapsule
                        size="sm"
                        onClick={async () => {
                          const ok = await copyToClipboard(it.uri);
                          pushToast(ok ? '已复制链接到剪贴板' : '复制失败', ok ? 'accent' : 'danger');
                        }}
                      >
                        <Copy className="w-3 h-3" /> 复制链接
                      </GlassCapsule>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
};

function CoverReview({missing}: {missing: CreatorDiscoverProfile[]}) {
  const [list, setList] = useState<CreatorDiscoverProfile[]>([]);
  const first = list[0];
  const next = () => setList(prev => prev[0] === first ? prev.slice(1) : prev);
  if (!first) return missing.length ? <GlassCapsule size="sm" onClick={() => setList(missing)}>逐个补图</GlassCapsule> : null;
  return <div className="w-full min-w-0 space-y-2 text-xs">
    <div className="flex gap-3 items-center flex-wrap">
      <strong className="break-all">{first.display_name || first.canonical_name}</strong>
      <span>本页还剩 {list.length} 位</span>
      <button onClick={next}>跳过</button>
      <button onClick={() => setList([])}>结束</button>
    </div>
    <CoverPicker key={first.canonical_key} owner={first.canonical_key} afterSave={next}/>
  </div>;
}

function CoverPicker({owner, afterSave}: {owner: string; afterSave?: () => void}) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(!!afterSave);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const { captureSession, authUser } = useApp();
  const endpoint = '/api/v1/creators/discover/picture';
  const pictures = useQuery({
    queryKey: ['creator-cover', authUser?.id, owner],
    enabled: open, retry: false,
    queryFn: () => transport.request<{revision:string; candidates:string[]; manual:boolean}>(endpoint, {
      method:'POST', body: JSON.stringify({key:owner}),
    }),
  });
  const save = async (candidate: string, file?: File) => {
    if (!pictures.data || busy || pictures.isFetching) return;
    const current = captureSession();
    if (file && file.size > 3145728) { setMessage('图片不能超过 3 MB'); return; }
    setBusy(true);
    setMessage('');
    try {
      let upload = '';
      if (file) {
        const data = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result));
          reader.onerror = () => reject(new Error('无法读取图片'));
          reader.readAsDataURL(file);
        });
        upload = data.split(',')[1] || '';
        if (!upload) throw new Error('无法读取图片');
      }
      if (!current()) return;
      await transport.request(endpoint, {method:'POST', body:JSON.stringify({
        key:owner, candidate, upload, revision:pictures.data.revision,
      })});
      if (!current()) return;
      setOpen(false);
      setMessage('已设为榜单封面');
      afterSave?.();
      await qc.invalidateQueries({queryKey:['v1-creator-discover']});
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '封面未保存，请重新选择');
      void pictures.refetch();
    } finally { setBusy(false); }
  };
  return <section className="space-y-2 text-xs">
    <button type="button" disabled={busy} onClick={() => { setOpen(!open); setMessage(''); }}
      className="text-[var(--text-dim)] hover:text-white py-1">{open ? '收起' : '设置榜单封面'}</button>
    {open && (pictures.isError ? <button onClick={() => void pictures.refetch()}>加载失败，重试</button>
      : pictures.isFetching || !pictures.data ? <span>正在查找图片…</span>
      : afterSave && pictures.data.manual ? <span>已有手选封面，请跳过。</span>
      : <div className="space-y-2">
        {pictures.data.candidates.length > 0 && <>
          <p>旧图可能不准确，确认是本人后点击设为封面。</p>
          <div className="flex gap-2 flex-wrap">{pictures.data.candidates.map((url,i) =>
            <button key={url} type="button" disabled={busy} onClick={() => void save(url)}
              aria-label={`使用第${i+1}张作为榜单封面`}>
              <img src={transport.resolveMediaUrl(url)} className="rounded-lg w-20 h-24 object-cover" alt="待确认" />
            </button>)}</div>
        </>}
        <label className="inline-block cursor-pointer underline">选择本机图片
          <input type="file" className="sr-only" accept="image/jpeg,image/png,image/webp" disabled={busy}
            onChange={e => {const file=e.currentTarget.files?.[0]; e.currentTarget.value=''; if (file) void save('',file);}} />
        </label>
        <p className="text-[var(--text-dim)]">对所有成员可见，自动更新会保留你的选择。</p>
      </div>)}
    <span role="status">{busy ? '正在保存…' : message}</span>
  </section>;
}
