import { CreatorSourceNotice } from '@/components/SiteRepairLink';
import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bell,
  Check,
  CheckCircle2,
  Compass,
  Copy,
  ExternalLink,
  EyeOff,
  Flame,
  Image as ImageIcon,
  Magnet,
  Plug,
  RefreshCw,
  Search,
  Sparkles,
  TrendingUp,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { copyToClipboard } from '@/utils/clipboard';
import {
  dismissDiscoveredCreatorV1,
  fetchCreatorDiscoverSourcesV1,
  fetchCreatorDiscoverV1,
  keepCreatorClue,
  refreshCreatorDiscoverV1,
  sniffDiscoveredCreatorV1,
  subscribeDiscoveredCreatorV1,
  type CreatorDiscoverProfile,
  type CreatorSniffItem,
  type CreatorSniffResponse,
} from '@/api/averaV1';
import {
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

interface CreatorDiscoverViewProps {
  isAdmin: boolean;
  onOpenOwnedCreator?: (creatorId: number) => void;
  externalSearch?: string;
}

const TIER_STYLES: Record<string, string> = {
  殿堂级: 'bg-amber-500/20 text-[var(--gold)] border-amber-400/35',
  顶流热门: 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.45)]',
  口碑精选: 'bg-emerald-500/18 text-emerald-300 border-emerald-400/30',
  风格宝藏: 'bg-sky-500/18 text-sky-300 border-sky-400/30',
};

const PAGE_SIZE = 36;

export const CreatorDiscoverView: React.FC<CreatorDiscoverViewProps> = ({
  isAdmin,
  onOpenOwnedCreator,
  externalSearch = '',
}) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, authUser, openLightbox } = useApp();

  // Default strictly to 'unowned' (站外热榜 · 未收录) so external leaderboard is NEVER confused with local NAS library!
  const [scope, setScope] = useState<'unowned' | 'owned' | 'all'>('unowned');
  const [category, setCategory] = useState<string>('all');
  const [style, setStyle] = useState<string>('');
  const [source, setSource] = useState<string>('all');
  const [localQ, setLocalQ] = useState<string>('');
  const [limit, setLimit] = useState<number>(PAGE_SIZE);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [busyKey, setBusyKey] = useState<string>('');
  const [activeProfile, setActiveProfile] = useState<CreatorDiscoverProfile | null>(null);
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

  const effectiveQ = (localQ || externalSearch).trim();

  // Reset pagination whenever filters change
  useEffect(() => {
    setLimit(PAGE_SIZE);
  }, [scope, category, style, source, effectiveQ]);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['v1-creator-discover', scope, category, style, source, effectiveQ, limit],
    queryFn: () =>
      fetchCreatorDiscoverV1({
        scope,
        category,
        style,
        source,
        q: effectiveQ,
        limit,
        offset: 0,
      }),
    staleTime: 30_000,
    placeholderData: (prev) => prev,
  });

  const { data: sourcesInfo, refetch: refetchSources } = useQuery({
    queryKey: ['v1-creator-discover-sources'],
    queryFn: fetchCreatorDiscoverSourcesV1,
    staleTime: 60_000,
  });

  // Gentle auto-refresh while background YuNet visual preview fetcher is warming real thumbnails!
  useEffect(() => {
    if (!data?.visuals_warming) return;
    const tid = window.setTimeout(() => {
      void refetch();
    }, 3500);
    return () => window.clearTimeout(tid);
  }, [data?.visuals_warming, data?.items?.length, refetch]);

  const items = data?.items ?? [];
  const categories = data?.categories ?? [
    { key: 'all', label: '全部分类' },
    { key: 'onlyfans', label: 'OnlyFans' },
    { key: 'twitter_creator', label: '推特女菩萨' },
    { key: 'cn_selfie', label: '国产网黄自拍' },
    { key: 'cn_studio', label: '热门厂牌' },
  ];
  const styles = data?.styles ?? [];
  const userTaste = data?.user_taste_tags ?? [];
  const sourceOpts = data?.sources ?? [];
  const pluginCount = sourcesInfo?.registered_plugins?.length ?? 0;

  const openOwnedWorks = (cid: number) => {
    if (onOpenOwnedCreator) {
      onOpenOwnedCreator(cid);
    } else {
      navigate(`/library?ct=cn_selfie&creator=${cid}`);
    }
  };

  const handleCopyKeywords = async (c: CreatorDiscoverProfile) => {
    const terms =
      c.search_keywords?.length > 0
        ? c.search_keywords.slice(0, 3).join(' / ')
        : [c.canonical_name, ...(c.aliases || []).slice(0, 2)].join(' / ');
    const ok = await copyToClipboard(terms);
    pushToast(ok ? `已复制搜索词：${terms}` : '复制失败，请手动复制', ok ? 'accent' : 'danger');
  };

  const handleSniff = async (c: CreatorDiscoverProfile) => {
    setSniffModal({ creatorName: c.display_name || c.canonical_name, loading: true, data: null, error: '' });
    try {
      const res = await sniffDiscoveredCreatorV1({
        name: c.canonical_name,
        aliases: c.aliases,
        handles: c.handles,
        limit: 20,
      });
      setSniffModal({ creatorName: c.display_name || c.canonical_name, loading: false, data: res, error: '' });
    } catch (e) {
      setSniffModal({
        creatorName: c.display_name || c.canonical_name,
        loading: false,
        data: null,
        error: e instanceof Error ? e.message : '嗅探请求失败',
      });
    }
  };

  const handleSubscribe = async (c: CreatorDiscoverProfile) => {
    const k = `sub-${c.canonical_key || c.canonical_name}`;
    setBusyKey(k);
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
      pushToast(
        res.subscribed
          ? `已将「${c.display_name || c.canonical_name}」送入订阅池自动追更`
          : `已取消追更「${c.display_name || c.canonical_name}」`,
        res.subscribed ? 'accent' : 'info',
      );
      if (activeProfile && activeProfile.canonical_name === c.canonical_name) {
        setActiveProfile({ ...activeProfile, subscribed: res.subscribed, creator_id: res.creator_id || activeProfile.creator_id });
      }
      void qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
      void qc.invalidateQueries({ queryKey: ['v1-creator-subscriptions'] });
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '追更操作失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleDismiss = async (c: CreatorDiscoverProfile) => {
    const ck = c.canonical_key || c.canonical_name;
    setBusyKey(`dismiss-${ck}`);
    try {
      await dismissDiscoveredCreatorV1(ck, true);
      pushToast(`已隐藏「${c.display_name || c.canonical_name}」，后续不再推荐`, 'info');
      if (activeProfile && (activeProfile.canonical_key || activeProfile.canonical_name) === ck) {
        setActiveProfile(null);
      }
      void qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '操作失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleRefreshBoard = async () => {
    setRefreshing(true);
    try {
      const res = await refreshCreatorDiscoverV1({ warm_visuals: true, visual_limit: 18 });
      const parts: string[] = [];
      if (res.plugins_run > 0) parts.push(`同步 ${res.plugins_run} 个热榜插件（更新 ${res.ingested} 条）`);
      if (res.visuals_queued > 0) parts.push(`后台补齐 ${res.visuals_queued} 位真人预览图`);
      pushToast(parts.length > 0 ? parts.join(' · ') : '榜单与预览图均已是最新状态', 'accent');
      await Promise.all([refetch(), refetchSources()]);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '同步榜单失败', 'danger');
    } finally {
      setRefreshing(false);
    }
  };

  const resolvePreviewUrls = (c: CreatorDiscoverProfile): string[] => {
    const raw = (c.preview_images && c.preview_images.length > 0)
      ? c.preview_images
      : c.avatar_url
        ? [c.avatar_url]
        : [];
    return raw.filter(Boolean).map((u) => transport.resolveMediaUrl(u));
  };

  return (
    <div className="space-y-5">
      {/* 顶部清晰边界与控制台（物理与视觉双重隔离「站外热榜」与「我的本地库」） */}
      <div className="glass-card edge-light p-4 md:p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-violet-500/20 text-violet-200 border border-violet-400/35 inline-flex items-center gap-1">
                <TrendingUp className="w-3 h-3" /> 站外雷达与热度发现
              </span>
              {data?.visuals_warming ? (
                <span className="px-2 py-0.5 rounded-full text-[10px] bg-amber-500/15 text-[var(--gold)] border border-amber-400/25 inline-flex items-center gap-1">
                  <RefreshCw className="w-3 h-3 animate-spin" /> 正在后台拉取真人预览图…
                </span>
              ) : null}
            </div>
            <p className="text-xs text-[var(--text-dim)] leading-relaxed max-w-2xl">
              这里展示<strong className="text-white">站外热榜与精选发现</strong>，与你的本地片库严格隔离：点开卡片看真人预览与代表作，满意就一键「嗅探」或「追更」送入订阅池；下载入库后自动标记为绿色「已入库」。
            </p>
            {userTaste.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5 pt-0.5 text-[11px]">
                <span className="text-[var(--gold)] inline-flex items-center gap-1 font-medium">
                  <Sparkles className="w-3 h-3" /> 结合你的观影口味排序：
                </span>
                {userTaste.slice(0, 6).map((t) => (
                  <span
                    key={t}
                    className="px-2 py-0.5 rounded-full bg-amber-500/15 text-[var(--gold)] border border-amber-400/25"
                  >
                    {t}
                  </span>
                ))}
              </div>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                value={localQ}
                onChange={(e) => setLocalQ(e.target.value)}
                placeholder="搜艺名 / 风格 / 代表作…"
                className="w-44 sm:w-52 pl-8 pr-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--accent)]"
              />
            </div>
            {isAdmin ? (
              <>
                <GlassCapsule
                  size="sm"
                  onClick={() => void handleRefreshBoard()}
                  disabled={refreshing}
                  title="拉取已接入的外部热榜插件，并为缺少封面的创作者自动补齐真人预览图"
                >
                  <RefreshCw className={`w-3.5 h-3.5 text-[var(--ink)] ${refreshing ? 'animate-spin' : ''}`} />
                  {refreshing ? '同步中…' : '同步榜单与预览图'}
                </GlassCapsule>
                <GlassCapsule
                  size="sm"
                  onClick={() => navigate('/admin?tab=plugins')}
                  title="在插件中心安装或通过 MCP 接入实时社区/推特/Telegram 热榜源"
                >
                  <Plug className="w-3.5 h-3.5 text-violet-300" />
                  {pluginCount > 0 ? `外部热榜插件 (${pluginCount})` : '接入实时热榜插件'}
                </GlassCapsule>
              </>
            ) : null}
          </div>
        </div>

        {/* 核心防混淆分段开关：默认只看「站外未收录」 */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 pt-1 border-t border-white/[0.06]">
          <div className="inline-flex items-center gap-1 p-1 rounded-full glass-bar edge-light-subtle">
            <GlassCapsule
              size="sm"
              active={scope === 'unowned'}
              onClick={() => setScope('unowned')}
            >
              <Flame className="w-3.5 h-3.5 text-[var(--gold)]" />
              站外热榜 · 未收录
              {data ? <span className="tabular-nums opacity-80">({data.unowned_total})</span> : null}
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              active={scope === 'owned'}
              onClick={() => setScope('owned')}
            >
              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-300" />
              榜单中我已收录
              {data ? <span className="tabular-nums opacity-80">({data.owned_total})</span> : null}
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              active={scope === 'all'}
              onClick={() => setScope('all')}
            >
              全部榜单
              {data ? <span className="tabular-nums opacity-80">({data.owned_total + data.unowned_total})</span> : null}
            </GlassCapsule>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {categories.map((cat) => (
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
        </div>

        {/* 来源过滤（外部实时热榜插件 vs 精选底库） + 风格标签 */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
          {styles.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5">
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
          ) : <div />}

          {sourceOpts.length > 1 ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[var(--text-faint)]">来源：</span>
              {sourceOpts.map((so) => (
                <button
                  key={so.key}
                  type="button"
                  onClick={() => setSource(so.key)}
                  className={[
                    'px-2.5 py-0.5 rounded-full border cursor-pointer transition-colors',
                    source === so.key
                      ? 'bg-violet-500/25 text-violet-100 border-violet-400/45 font-semibold'
                      : 'bg-white/[0.04] text-white/70 border-[var(--stroke)] hover:bg-white/[0.10]',
                  ].join(' ')}
                >
                  {so.label} ({so.count})
                </button>
              ))}
            </div>
          ) : null}
        </div>
      </div>

      {/* 真图视觉卡片墙（无 60 人上限，支持加载更多） */}
      {isLoading && items.length === 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <SkeletonBlock key={i} className="h-80 rounded-3xl" />
          ))}
        </div>
      ) : isError ? (
        <EmptyGlassState
          title="热门网黄榜加载失败"
          desc="请检查与服务器的连接状态后重试。"
          action={<PrimaryCta size="sm" onClick={() => void refetch()}>重新加载</PrimaryCta>}
        />
      ) : items.length === 0 ? (
        <EmptyGlassState
          title={scope === 'owned' ? '榜单中暂时还没有你库内已收录的创作者' : '当前筛选条件下没有匹配的创作者'}
          desc={
            scope === 'owned'
              ? '切换回「站外热榜 · 未收录」探索新面孔，或接入热榜插件自动同步最新创作者。'
              : '试试放宽风格与搜索条件，或点击右上角「同步榜单与预览图」。'
          }
          action={
            <GlassCapsule
              size="sm"
              onClick={() => {
                setScope('unowned');
                setCategory('all');
                setStyle('');
                setSource('all');
                setLocalQ('');
              }}
            >
              重置筛选
            </GlassCapsule>
          }
        />
      ) : (
        <>
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
            {items.map((c) => {
              const isOwned = c.owned_count > 0;
              const previews = resolvePreviewUrls(c);
              const avatarSrc = c.avatar_url ? transport.resolveMediaUrl(c.avatar_url) : previews[0] || '';
              const tierCls = TIER_STYLES[c.tier] || 'bg-white/[0.08] text-white/85 border-white/15';
              const subBusy = busyKey === `sub-${c.canonical_key || c.canonical_name}`;
              const isPlugin = c.source === 'plugin';

              return (
                <article
                  key={c.canonical_key || c.canonical_name}
                  className={[
                    'group rounded-3xl overflow-hidden flex flex-col justify-between transition-all shadow-lg bg-[#14111A]/90 border',
                    isOwned
                      ? 'border-emerald-400/35 hover:border-emerald-400/70'
                      : 'border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)]',
                  ].join(' ')}
                >
                  {/* 上半区：真人预览图舞台（3 图杂志拼贴 / 单图铺满 / 温柔加载态） */}
                  <div>
                    <div
                      onClick={() => setActiveProfile(c)}
                      className="relative aspect-[16/10] bg-[#1B1723] overflow-hidden cursor-pointer"
                    >
                      {previews.length >= 3 ? (
                        <div className="grid grid-cols-12 gap-0.5 w-full h-full">
                          <div className="col-span-7 h-full overflow-hidden">
                            <img
                              src={previews[0]}
                              alt={c.display_name || c.canonical_name}
                              loading="lazy"
                              className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                            />
                          </div>
                          <div className="col-span-5 grid grid-rows-2 gap-0.5 h-full">
                            <div className="overflow-hidden">
                              <img
                                src={previews[1]}
                                alt=""
                                loading="lazy"
                                className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                              />
                            </div>
                            <div className="overflow-hidden">
                              <img
                                src={previews[2]}
                                alt=""
                                loading="lazy"
                                className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                              />
                            </div>
                          </div>
                        </div>
                      ) : previews.length === 2 ? (
                        <div className="grid grid-cols-2 gap-0.5 w-full h-full">
                          {previews.map((u, idx) => (
                            <img
                              key={idx}
                              src={u}
                              alt=""
                              loading="lazy"
                              className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                            />
                          ))}
                        </div>
                      ) : previews.length === 1 ? (
                        <img
                          src={previews[0]}
                          alt={c.display_name || c.canonical_name}
                          loading="lazy"
                          className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                        />
                      ) : (
                        <div
                          className="w-full h-full flex flex-col items-center justify-center gap-1.5 text-[var(--text-faint)]"
                          style={{
                            background:
                              'radial-gradient(circle at 25% 25%, rgba(var(--accent-rgb),0.26), transparent 60%), #181420',
                          }}
                        >
                          <ImageIcon className="w-6 h-6 opacity-60" />
                          <span className="text-[11px]">
                            {data?.visuals_warming ? '正在自动拉取真人预览…' : '点击查看档案或点右上角补图'}
                          </span>
                        </div>
                      )}

                      <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-[#14111A] via-[#14111A]/20 to-black/35" />

                      {/* 左上角：绝对防混淆身份标识（绿=本地已有 / 紫金=站外热榜） */}
                      <div className="absolute top-2.5 left-2.5 flex flex-wrap items-center gap-1.5 z-10">
                        {isOwned ? (
                          <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/90 text-slate-950 shadow inline-flex items-center gap-1 tabular-nums">
                            <CheckCircle2 className="w-3 h-3" /> 库内已收 {c.owned_count} 部
                          </span>
                        ) : (
                          <span
                            className={[
                              'px-2.5 py-0.5 rounded-full text-[11px] font-bold shadow backdrop-blur-md border inline-flex items-center gap-1',
                              isPlugin
                                ? 'bg-violet-600/85 text-white border-violet-300/40'
                                : 'bg-black/70 text-amber-200 border-amber-400/35',
                            ].join(' ')}
                          >
                            <Flame className="w-3 h-3" />
                            {c.trend_badge || (isPlugin ? c.source_name || '实时热榜' : '站外发现')}
                          </span>
                        )}
                        {isPlugin && !isOwned && c.source_name ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-black/65 text-violet-200 border border-white/15 backdrop-blur-md">
                            {c.source_name}
                          </span>
                        ) : null}
                      </div>

                      {/* 右上角：不感兴趣隐藏按钮（仅未收录外部卡片） */}
                      {isAdmin && !isOwned ? (
                        <button
                          type="button"
                          title="不感兴趣，隐藏此推荐"
                          disabled={busyKey === `dismiss-${c.canonical_key || c.canonical_name}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleDismiss(c);
                          }}
                          className="absolute top-2.5 right-2.5 z-10 w-7 h-7 rounded-full bg-black/60 hover:bg-black/85 text-white/75 hover:text-white border border-white/15 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center cursor-pointer"
                        >
                          <EyeOff className="w-3.5 h-3.5" />
                        </button>
                      ) : null}

                      {/* 左下角：头像 + 中文名叠层 */}
                      <div className="absolute bottom-2.5 left-3 right-3 z-10 flex items-end gap-2.5">
                        <div className="w-11 h-11 rounded-full overflow-hidden border-2 border-white/30 bg-[#1F1A28] shrink-0 shadow-lg flex items-center justify-center">
                          {avatarSrc ? (
                            <img
                              src={avatarSrc}
                              alt={c.display_name || c.canonical_name}
                              loading="lazy"
                              className="w-full h-full object-cover object-top"
                            />
                          ) : (
                            <span className="text-sm font-extrabold text-[var(--ink)]">
                              {(c.display_name || c.canonical_name).slice(0, 1).toUpperCase()}
                            </span>
                          )}
                        </div>
                        <div className="min-w-0 flex-1 pb-0.5">
                          <div className="flex items-center gap-1.5">
                            <h3 className="text-sm font-bold text-white truncate pill-shadow-text">
                              {c.display_name || c.canonical_name}
                            </h3>
                            <span className={`px-1.5 py-0.2 rounded-full text-[10px] font-semibold border shrink-0 ${tierCls}`}>
                              {c.tier || '口碑精选'}
                            </span>
                          </div>
                          <div className="flex items-center gap-1.5 text-[11px] text-white/75 truncate">
                            <span>{c.platform || '网黄自拍'}</span>
                            {c.handles?.[0] ? (
                              <>
                                <span className="opacity-40">·</span>
                                <span className="font-mono text-white/85 truncate">{c.handles[0]}</span>
                              </>
                            ) : null}
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* 中间信息区：口味理由 + 简介 + 风格 + 近期热点/代表系列 */}
                    <div className="p-4 space-y-2.5">
                      {c.match_reason ? (
                        <div className="px-2.5 py-1 rounded-xl bg-amber-500/[0.09] border border-amber-400/20 text-[11px] text-[var(--gold)] flex items-center gap-1.5">
                          <Sparkles className="w-3 h-3 shrink-0" />
                          <span className="truncate">{c.match_reason}</span>
                        </div>
                      ) : null}

                      <p
                        onClick={() => setActiveProfile(c)}
                        className="text-xs text-white/80 leading-relaxed line-clamp-2 cursor-pointer hover:text-white"
                      >
                        {c.bio}
                      </p>

                      {c.style_tags && c.style_tags.length > 0 ? (
                        <div className="flex flex-wrap gap-1.5">
                          {c.style_tags.slice(0, 4).map((tg) => (
                            <button
                              key={tg}
                              type="button"
                              onClick={() => setStyle(tg === style ? '' : tg)}
                              className={[
                                'px-2 py-0.5 rounded-full text-[11px] border cursor-pointer transition-colors',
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

                      {(c.recent_highlights?.length || c.signature_works?.length) ? (
                        <div className="text-[11px] text-[var(--text-dim)] truncate">
                          <span className="text-white/55">
                            {c.recent_highlights?.length ? '近期热议：' : '代表系列：'}
                          </span>
                          {(c.recent_highlights?.length ? c.recent_highlights : c.signature_works).slice(0, 2).join(' · ')}
                        </div>
                      ) : null}
                    </div>
                  </div>

                  {/* 底部操作栏：已入库突出直达本地播放；未收录突出嗅探与追更 */}
                  <div className="px-4 py-3 border-t border-white/[0.07] flex flex-wrap items-center justify-between gap-2 bg-black/20">
                    {isOwned && c.creator_id ? (
                      <>
                        <button
                          type="button"
                          onClick={() => openOwnedWorks(c.creator_id!)}
                          className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-400/40 text-emerald-200 text-xs font-semibold cursor-pointer transition-colors"
                        >
                          看本地作品 ({c.owned_count} 部) <ExternalLink className="w-3 h-3" />
                        </button>
                        {isAdmin ? (
                          <div className="flex items-center gap-1.5">
                            <GlassCapsule size="sm" onClick={() => void handleSniff(c)}>
                              <Magnet className="w-3 h-3 text-[var(--ink)]" /> 嗅探新作
                            </GlassCapsule>
                            <GlassCapsule
                              size="sm"
                              active={Boolean(c.subscribed)}
                              disabled={subBusy}
                              onClick={() => void handleSubscribe(c)}
                            >
                              {c.subscribed ? <Check className="w-3 h-3" /> : <Bell className="w-3 h-3" />}
                              {c.subscribed ? '已追更' : '追更'}
                            </GlassCapsule>
                          </div>
                        ) : null}
                      </>
                    ) : (
                      <>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <GlassCapsule size="sm" onClick={() => void handleCopyKeywords(c)}>
                            <Copy className="w-3 h-3" /> 复制搜词
                          </GlassCapsule>
                          {isAdmin ? (
                            <>
                              <GlassCapsule size="sm" onClick={() => void handleSniff(c)}>
                                <Magnet className="w-3 h-3 text-[var(--ink)]" /> 嗅探
                              </GlassCapsule>
                              <GlassCapsule
                                size="sm"
                                active={Boolean(c.subscribed)}
                                disabled={subBusy}
                                onClick={() => void handleSubscribe(c)}
                              >
                                {c.subscribed ? <Check className="w-3 h-3" /> : <Bell className="w-3 h-3" />}
                                {c.subscribed ? '已追更' : '追更'}
                              </GlassCapsule>
                            </>
                          ) : null}
                        </div>
                        <button
                          type="button"
                          onClick={() => setActiveProfile(c)}
                          className="text-[11px] text-white/70 hover:text-white cursor-pointer"
                        >
                          看完整档案 →
                        </button>
                      </>
                    )}
                  </div>
                </article>
              );
            })}
          </div>

          {/* 真实分页加载更多（无 60 人硬截断） */}
          {data?.has_more ? (
            <div className="flex justify-center pt-2">
              <GlassCapsule
                size="md"
                edgeLight
                onClick={() => setLimit((prev) => prev + PAGE_SIZE)}
              >
                加载更多创作者（当前已显示 {items.length} / {data.total} 位）
              </GlassCapsule>
            </div>
          ) : null}
        </>
      )}

      {/* 创作者完整视觉档案抽屉弹窗（点击任意卡片打开，可放大预览图，绝不误导为本地播放） */}
      {activeProfile ? (
        <div
          className="fixed inset-0 z-50 bg-black/78 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setActiveProfile(null)}
        >
          <div
            className="w-full max-w-2xl max-h-[86vh] overflow-y-auto rounded-3xl glass-bar edge-light p-5 md:p-6 space-y-4 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-lg font-bold text-white">
                    {activeProfile.display_name || activeProfile.canonical_name}
                  </h3>
                  {activeProfile.owned_count > 0 ? (
                    <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/25 text-emerald-200 border border-emerald-400/40">
                      库内已收 {activeProfile.owned_count} 部
                    </span>
                  ) : (
                    <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-violet-500/20 text-violet-200 border border-violet-400/35">
                      站外未收录 · {activeProfile.source_name || '精选发现'}
                    </span>
                  )}
                </div>
                <div className="text-xs text-[var(--text-dim)] flex flex-wrap items-center gap-2">
                  <span>{activeProfile.platform}</span>
                  <span>·</span>
                  <span>{activeProfile.tier}</span>
                  {activeProfile.aliases?.length ? (
                    <>
                      <span>·</span>
                      <span>别名：{activeProfile.aliases.join(' / ')}</span>
                    </>
                  ) : null}
                  {activeProfile.handles?.length ? (
                    <>
                      <span>·</span>
                      <span className="font-mono text-white/85">{activeProfile.handles.join(' ')}</span>
                    </>
                  ) : null}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setActiveProfile(null)}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* 真人预览图条（点击任意一张进全局灯箱大图） */}
            {resolvePreviewUrls(activeProfile).length > 0 ? (
              <div className="grid grid-cols-3 gap-2.5">
                {resolvePreviewUrls(activeProfile).map((url, idx, all) => (
                  <button
                    key={url}
                    type="button"
                    onClick={() =>
                      openLightbox(
                        all.map((u) => ({ url: u, title: activeProfile.display_name || activeProfile.canonical_name })),
                        idx,
                      )
                    }
                    className="aspect-[3/4] rounded-2xl overflow-hidden bg-black/50 border border-white/15 hover:border-[var(--ink)] cursor-pointer group"
                  >
                    <img
                      src={url}
                      alt=""
                      className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                    />
                  </button>
                ))}
              </div>
            ) : null}

            {activeProfile.match_reason ? (
              <div className="px-3 py-2 rounded-2xl bg-amber-500/12 border border-amber-400/25 text-xs text-[var(--gold)] flex items-center gap-2">
                <Sparkles className="w-4 h-4 shrink-0" />
                <span>{activeProfile.match_reason}</span>
              </div>
            ) : null}

            <p className="text-sm text-white/85 leading-relaxed">{activeProfile.bio}</p>

            {activeProfile.style_tags?.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {activeProfile.style_tags.map((t) => (
                  <span key={t} className="px-2.5 py-0.5 rounded-full text-xs bg-white/[0.07] text-white/90 border border-white/15">
                    #{t}
                  </span>
                ))}
              </div>
            ) : null}

            {activeProfile.recent_highlights && activeProfile.recent_highlights.length > 0 ? (
              <div className="space-y-1.5">
                <div className="text-xs font-semibold text-white/80">近期热议与最新动态</div>
                <ul className="space-y-1 text-xs text-[var(--text-dim)] list-disc list-inside">
                  {activeProfile.recent_highlights.map((h, i) => (
                    <li key={i}>{h}</li>
                  ))}
                </ul>
              </div>
            ) : activeProfile.signature_works?.length > 0 ? (
              <div className="text-xs text-[var(--text-dim)]">
                <span className="text-white/75 font-medium">代表系列：</span>
                {activeProfile.signature_works.join(' · ')}
              </div>
            ) : null}

            <div className="pt-3 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                {activeProfile.owned_count > 0 && activeProfile.creator_id ? (
                  <PrimaryCta
                    size="sm"
                    onClick={() => {
                      const cid = activeProfile.creator_id!;
                      setActiveProfile(null);
                      openOwnedWorks(cid);
                    }}
                  >
                    打开本地片库 ({activeProfile.owned_count} 部) <ExternalLink className="w-3.5 h-3.5" />
                  </PrimaryCta>
                ) : null}
                <GlassCapsule size="sm" onClick={() => void handleCopyKeywords(activeProfile)}>
                  <Copy className="w-3.5 h-3.5" /> 复制搜词
                </GlassCapsule>
                {isAdmin ? (
                  <>
                    <GlassCapsule size="sm" onClick={() => void handleSniff(activeProfile)}>
                      <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" /> 嗅探资源
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      active={Boolean(activeProfile.subscribed)}
                      onClick={() => void handleSubscribe(activeProfile)}
                    >
                      {activeProfile.subscribed ? <Check className="w-3.5 h-3.5" /> : <Bell className="w-3.5 h-3.5" />}
                      {activeProfile.subscribed ? '已在订阅池追更' : '加入追更雷达'}
                    </GlassCapsule>
                  </>
                ) : null}
              </div>
              {isAdmin && activeProfile.owned_count === 0 ? (
                <button
                  type="button"
                  onClick={() => void handleDismiss(activeProfile)}
                  className="text-xs text-[var(--text-dim)] hover:text-rose-300 inline-flex items-center gap-1 cursor-pointer"
                >
                  <EyeOff className="w-3.5 h-3.5" /> 不感兴趣
                </button>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {/* 资源嗅探结果弹窗 */}
      {sniffModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setSniffModal(null)}
        >
          <div
            className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-5 space-y-4 max-h-[82vh] flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <Magnet className="w-4 h-4 text-[var(--ink)] shrink-0" />
                <h3 className="text-sm font-bold text-white truncate">
                  跨源资源嗅探 · {sniffModal.creatorName}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setSniffModal(null)}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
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
                    key={`${it.uri}-${idx}`}
                    className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-3 text-xs"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="font-medium text-white truncate" title={it.title}>
                        {it.title}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
                        {it.size_text ? <span>{it.size_text}</span> : null}
                        {it.source ? <span>{it.source}</span> : null}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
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
