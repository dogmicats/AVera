import { CreatorSourceNotice } from '@/components/SiteRepairLink';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowUpRight, Bell, Building2, Camera, Check, Clock, Compass, Copy, Film, Layers, Magnet, PackageOpen, Sparkles, UserRound, X } from 'lucide-react';
import { formatBytes, formatTime } from '@/adapters/player';
import { transport } from '@/adapters/transport';
import { copyToClipboard } from '@/utils/clipboard';
import {
  claimCreatorSuggestionV1,
  claimItemToCreatorV1,
  cropCreatorAvatarV1,
  dismissCreatorSuggestionV1,
  fetchCategoryStudiosV1,
  fetchCreatorDetailV1,
  fetchCreatorSubscriptionsV1,
  fetchCreatorSuggestionsV1,
  fetchCreatorsV1,
  fetchDedupCandidatesV1,
  fetchUnassignedItemsV1,
  keepCreatorClue,
  resolveDedupCandidateV1,
  sniffCreatorResourcesV1,
  toggleCreatorSubscribeV1,
  unlinkCreatorWorkV1,
  type CreatorSniffItem,
  type CreatorSniffResponse,
  type CreatorV1,
  type StudioCardV1,
} from '@/api/averaV1';
import {
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

interface CreatorWallViewProps {
  creatorKind: 'cn_selfie' | 'western_performer' | 'creators';
  searchQuery: string;
  isAdmin: boolean;
}

function collectCreatorPreviewUrls(
  previewImages?: string[],
  previewPosters?: string[],
  avatarUrl?: string,
): string[] {
  const rawCandidates: Array<string | undefined> = [
    ...(Array.isArray(previewImages) ? previewImages : []),
    ...(Array.isArray(previewPosters) ? previewPosters : []),
    avatarUrl,
  ];
  const seen = new Set<string>();
  const urls: string[] = [];
  for (const entry of rawCandidates) {
    if (typeof entry !== 'string') continue;
    const trimmed = entry.trim();
    if (!trimmed) continue;
    const resolved = transport.resolveMediaUrl(trimmed).trim();
    if (!resolved || seen.has(resolved)) continue;
    seen.add(resolved);
    urls.push(resolved);
  }
  return urls;
}

interface LocalInfluencerCardProps {
  creator: CreatorV1;
  isSubscribed: boolean;
  onSelect: (creatorId: number) => void;
}

const LocalInfluencerCard: React.FC<LocalInfluencerCardProps> = ({
  creator,
  isSubscribed,
  onSelect,
}) => {
  const candidates = useMemo(
    () => collectCreatorPreviewUrls(creator.preview_images, creator.preview_posters, creator.avatar_url),
    [creator.preview_images, creator.preview_posters, creator.avatar_url],
  );
  const candidatesKey = candidates.join('\n');
  const [failedUrls, setFailedUrls] = useState<ReadonlySet<string>>(() => new Set());

  useEffect(() => {
    setFailedUrls((prev) => (prev.size === 0 ? prev : new Set()));
  }, [candidatesKey]);

  const markFailed = (url: string) => {
    setFailedUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  const handleImgLoad = (url: string) => (e: React.SyntheticEvent<HTMLImageElement>) => {
    if (e.currentTarget.naturalWidth === 0) markFailed(url);
  };

  const visiblePreviews = candidates.filter((url) => !failedUrls.has(url)).slice(0, 3);
  const initial = (creator.name || '?').trim().slice(0, 1).toUpperCase() || '?';

  return (
    <article
      onClick={() => onSelect(creator.id)}
      className="group glass-card overflow-hidden flex flex-col cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] transition-all min-w-0"
    >
      <div className="relative aspect-[16/10] w-full bg-[var(--card)] overflow-hidden">
        {visiblePreviews.length >= 3 ? (
          <div className="grid grid-cols-12 gap-0.5 w-full h-full">
            <div className="col-span-7 h-full min-h-0 min-w-0 overflow-hidden bg-black/30">
              <img
                key={visiblePreviews[0]}
                src={visiblePreviews[0]}
                alt={creator.name}
                loading="lazy"
                onLoad={handleImgLoad(visiblePreviews[0])}
                onError={() => markFailed(visiblePreviews[0])}
                className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
              />
            </div>
            <div className="col-span-5 grid grid-rows-2 gap-0.5 h-full min-h-0 min-w-0">
              <div className="h-full min-h-0 min-w-0 overflow-hidden bg-black/30">
                <img
                  key={visiblePreviews[1]}
                  src={visiblePreviews[1]}
                  alt=""
                  loading="lazy"
                  onLoad={handleImgLoad(visiblePreviews[1])}
                  onError={() => markFailed(visiblePreviews[1])}
                  className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                />
              </div>
              <div className="h-full min-h-0 min-w-0 overflow-hidden bg-black/30">
                <img
                  key={visiblePreviews[2]}
                  src={visiblePreviews[2]}
                  alt=""
                  loading="lazy"
                  onLoad={handleImgLoad(visiblePreviews[2])}
                  onError={() => markFailed(visiblePreviews[2])}
                  className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                />
              </div>
            </div>
          </div>
        ) : visiblePreviews.length === 2 ? (
          <div className="grid grid-cols-2 gap-0.5 w-full h-full">
            {visiblePreviews.map((url, idx) => (
              <div key={url} className="h-full min-h-0 min-w-0 overflow-hidden bg-black/30">
                <img
                  src={url}
                  alt={idx === 0 ? creator.name : ''}
                  loading="lazy"
                  onLoad={handleImgLoad(url)}
                  onError={() => markFailed(url)}
                  className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
                />
              </div>
            ))}
          </div>
        ) : visiblePreviews.length === 1 ? (
          <img
            key={visiblePreviews[0]}
            src={visiblePreviews[0]}
            alt={creator.name}
            loading="lazy"
            onLoad={handleImgLoad(visiblePreviews[0])}
            onError={() => markFailed(visiblePreviews[0])}
            className="w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
          />
        ) : (
          <div
            className="w-full h-full pb-6 flex flex-col items-center justify-center gap-1.5 text-[var(--text-faint)]"
            style={{
              background:
                'radial-gradient(circle at 25% 25%, rgba(var(--accent-rgb),0.22), transparent 65%)',
            }}
          >
            <span className="text-2xl font-bold text-[var(--ink)] opacity-80">{initial}</span>
            <span className="text-[11px] text-[var(--text-dim)]">暂无作品预览</span>
          </div>
        )}

        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-black/80 via-black/25 to-transparent" />

        <div className="absolute bottom-2.5 left-3 right-3 z-10 flex items-end justify-between gap-2 min-w-0">
          <div className="min-w-0">
            <div
              className="text-sm font-bold text-white truncate pill-shadow-text"
              title={creator.name}
            >
              {creator.name}
            </div>
            {creator.platform ? (
              <div className="text-[11px] text-white/75 truncate">{creator.platform}</div>
            ) : null}
          </div>
        </div>
      </div>

      <div className="px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 min-w-0 border-t border-[var(--stroke)]">
        <div className="flex flex-wrap items-center gap-1.5 text-[11px] min-w-0">
          <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] font-medium tabular-nums shrink-0">
            {creator.item_count} 部
          </span>
          {isSubscribed ? (
            <span className="px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 shrink-0">
              追更中
            </span>
          ) : null}
          {creator.open_duplicates > 0 ? (
            <span className="px-2 py-0.5 rounded-full bg-amber-500/20 text-[var(--gold)] tabular-nums shrink-0">
              {creator.open_duplicates} 重复
            </span>
          ) : null}
        </div>
        <span className="text-[11px] text-[var(--text-dim)] group-hover:text-white transition-colors shrink-0">
          查看作品 →
        </span>
      </div>
    </article>
  );
};

export const CreatorWallView: React.FC<CreatorWallViewProps> = ({
  creatorKind,
  searchQuery,
  isAdmin,
}) => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const qc = useQueryClient();
  const { pushToast, authUser } = useApp();

  const [sort, setSort] = useState<'count_desc' | 'name_asc' | 'recent'>(() => {
    try {
      const saved = localStorage.getItem(`avera_creator_sort_${creatorKind}`);
      if (saved === 'count_desc' || saved === 'name_asc' || saved === 'recent') return saved;
    } catch {
      // ignore storage error
    }
    return 'count_desc';
  });
  const updateSort = (next: 'count_desc' | 'name_asc' | 'recent') => {
    setSort(next);
    try {
      localStorage.setItem(`avera_creator_sort_${creatorKind}`, next);
    } catch {
      // ignore storage error
    }
  };
  // Sub-view state synced in URL searchParams so clicking into an item and pressing Back returns to the EXACT sub-view!
  const rawCreatorParam = Number(searchParams.get('creator') || 0);
  const selectedId = rawCreatorParam > 0 ? rawCreatorParam : null;
  const viewingUnassigned = searchParams.get('unassigned') === '1';
  const showDedup = searchParams.get('dedup') === '1';

  const setSelectedId = (id: number | null) => {
    const next = new URLSearchParams(searchParams);
    if (id !== null && id > 0) {
      next.set('creator', String(id));
      next.delete('unassigned');
    } else {
      next.delete('creator');
    }
    setSearchParams(next);
  };
  const setViewingUnassigned = (open: boolean) => {
    const next = new URLSearchParams(searchParams);
    if (open) {
      next.set('unassigned', '1');
      next.delete('creator');
    } else {
      next.delete('unassigned');
    }
    setSearchParams(next);
  };
  const setShowDedup = (open: boolean | ((prev: boolean) => boolean)) => {
    const val = typeof open === 'function' ? open(showDedup) : open;
    const next = new URLSearchParams(searchParams);
    if (val) {
      next.set('dedup', '1');
      next.delete('creator');
      next.delete('unassigned');
    } else {
      next.delete('dedup');
    }
    setSearchParams(next);
  };
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [busyKey, setBusyKey] = useState('');
  const [sniffModal, setSniffModal] = useState<{ creatorName: string; loading: boolean; data: CreatorSniffResponse | null; error: string } | null>(null);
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

  const { data: subResp, refetch: refetchSubs } = useQuery({
    queryKey: ['v1-creator-subscriptions'],
    queryFn: () => fetchCreatorSubscriptionsV1(),
    enabled: creatorKind === 'cn_selfie' || creatorKind === 'creators',
  });
  const subscribedIds = new Set<number>(subResp?.creator_ids ?? []);

  const handleSniffCreator = async (creatorId: number, creatorName: string) => {
    setSniffModal({ creatorName, loading: true, data: null, error: '' });
    try {
      const res = await sniffCreatorResourcesV1(creatorId, 20);
      setSniffModal({ creatorName, loading: false, data: res, error: '' });
    } catch (e) {
      setSniffModal({
        creatorName,
        loading: false,
        data: null,
        error: e instanceof Error ? e.message : '嗅探请求失败',
      });
    }
  };

  const handleToggleSubscribe = async (creatorId: number, creatorName: string) => {
    setBusyKey(`sub-${creatorId}`);
    try {
      const nextSub = !subscribedIds.has(creatorId);
      const res = await toggleCreatorSubscribeV1(creatorId, nextSub);
      pushToast(res.subscribed ? `已将「${creatorName}」加入自动追更嗅探` : `已取消追更「${creatorName}」`, res.subscribed ? 'accent' : 'info');
      await refetchSubs();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '订阅操作失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const { data: unassignedResp, isLoading: unassignedLoading } = useQuery({
    queryKey: ['v1-unassigned-items', creatorKind, searchQuery.trim()],
    queryFn: () => fetchUnassignedItemsV1('cn_selfie', searchQuery.trim(), 120),
    enabled: creatorKind === 'cn_selfie',
  });

  const { data: listResp, isLoading } = useQuery({
    queryKey: ['v1-creators-wall', creatorKind, searchQuery.trim(), sort],
    queryFn: () =>
      fetchCreatorsV1({
        creator_kind: creatorKind,
        q: searchQuery.trim() || undefined,
        sort,
        limit: 120,
        offset: 0,
      }),
  });

  const { data: detailResp, isLoading: detailLoading } = useQuery({
    queryKey: ['v1-creator-detail', selectedId],
    queryFn: () => fetchCreatorDetailV1(selectedId!),
    enabled: selectedId !== null,
  });

  const { data: suggestionsResp } = useQuery({
    queryKey: ['v1-creator-suggestions'],
    queryFn: () => fetchCreatorSuggestionsV1(16),
    enabled: isAdmin && selectedId === null && creatorKind === 'cn_selfie',
  });

  const { data: dedupResp, refetch: refetchDedup } = useQuery({
    queryKey: ['v1-dedup-candidates', showDedup],
    queryFn: () => fetchDedupCandidatesV1('open', 40),
    enabled: isAdmin && (showDedup || creatorKind === 'cn_selfie'),
  });

  const creators = listResp?.items ?? [];
  const totalCreators = listResp?.total ?? creators.length;
  const unassignedItems = unassignedResp?.items ?? [];
  const unassignedTotal = unassignedResp?.total ?? unassignedItems.length;
  const suggestions = suggestionsResp?.items ?? [];
  const dedupItems = dedupResp?.items ?? [];
  const dedupTotal = dedupResp?.total ?? dedupItems.length;

  const invalidateAll = () => {
    void qc.invalidateQueries({ queryKey: ['v1-creators-wall'] });
    void qc.invalidateQueries({ queryKey: ['v1-creator-detail'] });
    void qc.invalidateQueries({ queryKey: ['v1-creator-suggestions'] });
    void qc.invalidateQueries({ queryKey: ['v1-dedup-candidates'] });
    void qc.invalidateQueries({ queryKey: ['v1-unassigned-items'] });
  };

  // Sub-view C: Standalone / unassigned clips drawer
  if (viewingUnassigned && creatorKind === 'cn_selfie') {
    return (
      <div className="space-y-4">
        <div className="glass-card p-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <GlassCapsule size="sm" onClick={() => setViewingUnassigned(false)}>
              <ArrowLeft className="w-3.5 h-3.5" /> 返回网黄列表
            </GlassCapsule>
            <h2 className="text-base font-bold text-white">未归属散片 / 孤片</h2>
            <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums">
              {unassignedTotal} 部
            </span>
          </div>
          <span className="text-xs text-[var(--text-dim)]">可直接点击播放，也可按需一键归入已有网黄</span>
        </div>

        {unassignedLoading ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-video rounded-2xl" />
            ))}
          </div>
        ) : unassignedItems.length === 0 ? (
          <EmptyGlassState title="已全部归集完毕" desc="当前没有未归属的散片。" />
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {unassignedItems.map((w) => {
              const thumb = w.fanart || w.poster || '';
              return (
                <div key={w.id} className="glass-card overflow-hidden flex flex-col">
                  <div
                    onClick={() => navigate(`/item/${w.id}`)}
                    className="relative aspect-video bg-black/50 overflow-hidden cursor-pointer group"
                  >
                    {thumb ? (
                      <img
                        src={transport.resolveMediaUrl(thumb)}
                        alt={w.title || w.number}
                        loading="lazy"
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-xs text-[var(--text-faint)]">
                        暂无封面
                      </div>
                    )}
                  </div>
                  <div className="p-3 space-y-2 flex-1 flex flex-col justify-between">
                    <div
                      onClick={() => navigate(`/item/${w.id}`)}
                      className="text-xs font-semibold text-white line-clamp-2 cursor-pointer hover:text-[var(--ink)]"
                    >
                      {w.title || w.number}
                    </div>
                    {isAdmin && creators.length > 0 ? (
                      <select
                        defaultValue=""
                        disabled={busyKey === `assign-${w.id}`}
                        onChange={async (e) => {
                          const cid = Number(e.target.value);
                          if (!cid) return;
                          setBusyKey(`assign-${w.id}`);
                          try {
                            const res = await claimItemToCreatorV1(cid, w.id);
                            pushToast(`已归入「${String((res as { creator_name?: string }).creator_name || '')}」`, 'accent');
                            invalidateAll();
                          } finally {
                            setBusyKey('');
                          }
                        }}
                        className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-[11px] text-white cursor-pointer"
                      >
                        <option value="" className="bg-[#161215]">归入已有网黄…</option>
                        {creators.map((c) => (
                          <option key={c.id} value={c.id} className="bg-[#161215]">
                            {c.name} ({c.item_count}部)
                          </option>
                        ))}
                      </select>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    );
  }

  function renderSniffModal() {
    if (!sniffModal) return null;
    const items = sniffModal.data?.items ?? [];
    return (
      <div
        className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        onClick={() => setSniffModal(null)}
      >
        <div
          className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-5 space-y-4 max-h-[82vh] flex flex-col"
          onClick={(e) => e.stopPropagation()}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="text-sm font-bold text-white flex items-center gap-2">
                <Magnet className="w-4 h-4 text-[var(--ink)] shrink-0" />
                <span className="truncate">自动嗅探资源 · {sniffModal.creatorName}</span>
              </div>
              {sniffModal.data?.queries?.length ? (
                <div className="text-[11px] text-[var(--text-faint)] mt-0.5 truncate">
                  检索词：{sniffModal.data.queries.join(' · ')}
                </div>
              ) : null}
            </div>
            <button
              type="button"
              onClick={() => setSniffModal(null)}
              className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="overflow-y-auto space-y-2 pr-1">
            <CreatorSourceNotice failed={sniffModal.data?.failed_sources} hasItems={!!sniffModal.data?.items?.length}/>
            {sniffModal.loading ? (
              <div className="py-10 text-center text-xs text-[var(--text-dim)]">
                正在扩展别名与社交账号，跨公开索引源嗅探并过滤水印垃圾…
              </div>
            ) : sniffModal.error ? (
              <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-400/25 text-xs text-rose-200">
                {sniffModal.error}
              </div>
            ) : items.length === 0 ? (
              <EmptyGlassState
                title="暂未嗅探到可用直链或磁力"
                desc={sniffModal.data?.note || '可在设置中配置刮削代理或安装自定义嗅探源插件扩展抓取渠道。'}
              />
            ) : (
              items.map((it, idx) => (
                <div
                  key={`${it.uri}-${idx}`}
                  className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-3"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="text-xs font-medium text-white line-clamp-2">{it.title || it.label || it.uri}</div>
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                      {it.size_text ? (
                        <span className="px-1.5 py-0.5 rounded bg-white/[0.08] text-white/85 tabular-nums">{it.size_text}</span>
                      ) : null}
                      {it.source ? (
                        <span className="px-1.5 py-0.5 rounded bg-white/[0.06] text-[var(--text-dim)]">{it.source}</span>
                      ) : null}
                      {(it.badges ?? []).map((b) => (
                        <span key={b} className="px-1.5 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)]">{b}</span>
                      ))}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {isClueItem(it) && <button type="button" disabled={Boolean(clueStates[String(it.uri || '').trim()])} title="仅保留线索到我的待审池，不触发下载" onClick={() => void handleKeepClue(it)} className="cursor-pointer whitespace-nowrap rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-1 text-[11px] font-medium text-[var(--ink)] hover:border-[var(--stroke-hi)] disabled:cursor-not-allowed disabled:opacity-60">{clueLabels[clueStates[String(it.uri || '').trim()]] || '想看'}</button>}
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        const ok = await copyToClipboard(it.uri);
                        pushToast(ok ? '已复制磁力/资源链接' : '复制失败，请手动复制', ok ? 'accent' : 'danger');
                      }}
                    >
                      <Copy className="w-3 h-3" /> 复制
                    </GlassCapsule>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    );
  }

  // Sub-view B: Drilled-down creator works
  if (selectedId !== null) {
    const cr = detailResp?.creator;
    const works = detailResp?.works ?? [];
    const avatarSrc = cr?.avatar_url || cr?.preview_images?.[0] || cr?.preview_posters?.[0] || '';
    return (
      <div className="space-y-4">
        <div className="glass-card p-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <GlassCapsule size="sm" onClick={() => setSelectedId(null)}>
              <ArrowLeft className="w-3.5 h-3.5" /> 返回列表
            </GlassCapsule>
            <div className="w-11 h-11 rounded-full overflow-hidden border border-[var(--stroke-hi)] bg-white/[0.06] shrink-0 flex items-center justify-center">
              {avatarSrc ? (
                <img
                  src={transport.resolveMediaUrl(avatarSrc)}
                  alt={cr?.name || ''}
                  className="w-full h-full object-cover"
                />
              ) : (
                <UserRound className="w-5 h-5 text-[var(--text-dim)]" />
              )}
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="text-base font-bold text-white truncate">{cr?.name || '加载中…'}</h2>
                <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums shrink-0">
                  {cr?.item_count ?? works.length} 部作品
                </span>
              </div>
              {cr?.platform ? (
                <div className="text-[11px] text-[var(--text-dim)]">{cr.platform}</div>
              ) : null}
            </div>
          </div>
          {cr ? (
            <div className="flex flex-wrap items-center gap-2">
              <GlassCapsule
                size="sm"
                onClick={() => void handleSniffCreator(cr.id, cr.name)}
              >
                <Magnet className="w-3.5 h-3.5 text-[var(--ink)]" /> 嗅探资源
              </GlassCapsule>
              <GlassCapsule
                size="sm"
                active={subscribedIds.has(cr.id)}
                disabled={busyKey === `sub-${cr.id}`}
                onClick={() => void handleToggleSubscribe(cr.id, cr.name)}
              >
                <Bell className="w-3.5 h-3.5" /> {subscribedIds.has(cr.id) ? '追更中' : '追更新作'}
              </GlassCapsule>
              {isAdmin ? (
                <GlassCapsule
                  size="sm"
                  disabled={busyKey === `crop-${cr.id}`}
                  onClick={async () => {
                    setBusyKey(`crop-${cr.id}`);
                    try {
                      await cropCreatorAvatarV1(cr.id);
                      pushToast(`已为「${cr.name}」重新裁切头像`, 'accent');
                      invalidateAll();
                    } catch {
                      pushToast('重裁头像失败，请确认存在本地清晰帧', 'danger');
                    } finally {
                      setBusyKey('');
                    }
                  }}
                >
                  <Camera className="w-3.5 h-3.5" /> 重裁头像
                </GlassCapsule>
              ) : null}
              {isAdmin && cr.open_duplicates > 0 ? (
                <GlassCapsule
                  size="sm"
                  active={showDedup}
                  onClick={() => {
                    setSelectedId(null);
                    setShowDedup(true);
                  }}
                >
                  <Copy className="w-3.5 h-3.5 text-[var(--gold)]" /> 查重 ({cr.open_duplicates})
                </GlassCapsule>
              ) : null}
            </div>
          ) : null}
        </div>

        {detailLoading ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-video rounded-2xl" />
            ))}
          </div>
        ) : works.length === 0 ? (
          <EmptyGlassState title="该创作者名下暂无可见作品" desc="可能已被移出或不在当前权限范围内。" />
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {works.map((w) => {
              const thumb = w.fanart || w.poster || '';
              return (
                <div
                  key={w.id}
                  onClick={() => navigate(`/item/${w.id}`)}
                  className="group glass-card overflow-hidden cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
                >
                  <div className="relative aspect-video bg-black/50 overflow-hidden">
                    {thumb ? (
                      <img
                        src={transport.resolveMediaUrl(thumb)}
                        alt={w.title || w.number}
                        loading="lazy"
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                      />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-xs text-[var(--text-faint)]">
                        暂无封面
                      </div>
                    )}
                    {isAdmin ? (
                      <button
                        type="button"
                        title="移出该创作者名下"
                        onClick={async (e) => {
                          e.stopPropagation();
                          setBusyKey(`unlink-${w.id}`);
                          try {
                            await unlinkCreatorWorkV1(selectedId, w.id);
                            pushToast('已从该创作者档案移出', 'info');
                            invalidateAll();
                          } finally {
                            setBusyKey('');
                          }
                        }}
                        className="absolute top-2 right-2 w-7 h-7 rounded-full bg-black/65 text-white/80 hover:text-white opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center cursor-pointer"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    ) : null}
                  </div>
                  <div className="p-3 space-y-1">
                    <div className="text-xs font-semibold text-white line-clamp-2 leading-snug">
                      {w.title || w.number}
                    </div>
                    <div className="text-[11px] text-[var(--text-dim)] flex items-center justify-between gap-2 tabular-nums">
                      <span>{w.release || w.release_date || '—'}</span>
                      {w.studio ? <span className="truncate">{w.studio}</span> : null}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
        {renderSniffModal()}
      </div>
    );
  }

  // Sub-view A: Creator avatar wall + optional inline dedup & suggestions (STRICTLY owned local library!)
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[var(--text-dim)] tabular-nums">
            我已收录 {totalCreators} 位{creatorKind === 'western_performer' ? '欧美演员' : '网黄 / 创作者'}
          </span>
          <div className="flex items-center gap-1">
            {(
              [
                ['count_desc', '按作品数'],
                ['recent', '最近更新'],
                ['name_asc', '按名称'],
              ] as const
            ).map(([k, lbl]) => (
              <GlassCapsule key={k} size="sm" active={sort === k} onClick={() => updateSort(k)}>
                {lbl}
              </GlassCapsule>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {creatorKind === 'cn_selfie' ? (
            <GlassCapsule
              size="sm"
              edgeLight
              onClick={() => navigate('/discover?tab=creators')}
              title="前往发现页浏览站外实时热榜与未收录推荐（与本地片库完全隔离）"
            >
              <Compass className="w-3.5 h-3.5 text-[var(--ink)]" /> 去发现页逛站外热榜
              <ArrowUpRight className="w-3.5 h-3.5 text-[var(--ink)]" />
            </GlassCapsule>
          ) : null}
          {isAdmin ? (
            <>
              {suggestions.length > 0 ? (
                <GlassCapsule
                  size="sm"
                  active={showSuggestions}
                  onClick={() => setShowSuggestions((v) => !v)}
                >
                  <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 待归集 ({suggestions.length})
                </GlassCapsule>
              ) : null}
              <GlassCapsule
                size="sm"
                active={showDedup}
                onClick={() => setShowDedup((v) => !v)}
              >
                <Layers className="w-3.5 h-3.5 text-[var(--gold)]" /> 视觉查重
                {dedupTotal > 0 ? (
                  <span className="ml-1 px-1.5 py-0.2 rounded-full text-[10px] font-bold bg-[var(--accent)] text-[var(--on-accent)] tabular-nums">
                    {dedupTotal}
                  </span>
                ) : null}
              </GlassCapsule>
            </>
          ) : null}
        </div>
      </div>

      {/* Collapsible unclaimed creator suggestions */}
      {isAdmin && showSuggestions && suggestions.length > 0 ? (
        <div className="glass-card p-4 space-y-2.5 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-white">高置信待归集创作者（一键建卡，以后自动归拢）</span>
            <button
              type="button"
              onClick={() => setShowSuggestions(false)}
              className="text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              收起
            </button>
          </div>
          <div className="flex flex-wrap gap-2">
            {suggestions.map((sg) => (
              <div
                key={sg.name}
                className="inline-flex items-center gap-1.5 pl-3 pr-1.5 py-1 rounded-full bg-white/[0.05] border border-[var(--stroke)]"
              >
                <span className="font-medium text-white">{sg.name}</span>
                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{sg.count} 部</span>
                <button
                  type="button"
                  disabled={busyKey === `claim-${sg.name}`}
                  onClick={async () => {
                    setBusyKey(`claim-${sg.name}`);
                    try {
                      await claimCreatorSuggestionV1(sg.name, sg);
                      pushToast(`已归拢「${sg.name}」`, 'accent');
                      invalidateAll();
                    } finally {
                      setBusyKey('');
                    }
                  }}
                  className="px-2 py-0.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-semibold cursor-pointer"
                >
                  建卡
                </button>
                <button
                  type="button"
                  title="忽略并拉黑"
                  disabled={busyKey === `dismiss-${sg.name}`}
                  onClick={async () => {
                    setBusyKey(`dismiss-${sg.name}`);
                    try {
                      await dismissCreatorSuggestionV1(sg.name);
                      invalidateAll();
                    } finally {
                      setBusyKey('');
                    }
                  }}
                  className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
                >
                  <X className="w-3 h-3" />
                </button>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* Inline visual dedup side-by-side drawer with persuasive evidence */}
      {isAdmin && showDedup ? (
        <div className="glass-card p-4 space-y-3 text-xs border-[rgba(var(--ink-rgb),0.45)]">
          <div className="flex items-center justify-between gap-2">
            <div>
              <div className="font-semibold text-white">视觉指纹查重</div>
              <div className="text-[11px] text-[var(--text-dim)]">
                合并仅折叠为同影片多版本，不删除原始视频文件。
              </div>
            </div>
            <GlassCapsule size="sm" onClick={() => setShowDedup(false)}>
              关闭查重
            </GlassCapsule>
          </div>
          {dedupItems.length === 0 ? (
            <div className="py-6 text-center text-[var(--text-dim)]">当前没有待处理的视觉重复视频。</div>
          ) : (
            <div className="space-y-3.5 max-h-[640px] overflow-y-auto pr-1">
              {dedupItems.slice(0, 20).map((cand) => {
                const recKeep = cand.recommended_keep === 'b' ? 'b' : 'a';
                return (
                  <div
                    key={cand.id}
                    className="p-3.5 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 min-w-0">
                        <span className="px-2.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] font-bold tabular-nums shrink-0">
                          相似度 {Math.round(cand.confidence)}%
                        </span>
                        {cand.match_label ? (
                          <span className="px-2 py-0.5 rounded-full bg-white/[0.08] text-white/90 text-[11px] shrink-0">
                            {cand.match_label}
                          </span>
                        ) : null}
                        {cand.evidence_summary ? (
                          <span className="text-[11px] text-[var(--text-dim)] truncate">
                            {cand.evidence_summary}
                          </span>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap gap-1.5 shrink-0">
                        {recKeep === 'a' ? (
                          <PrimaryCta
                            size="sm"
                            disabled={busyKey === `dedup-${cand.id}`}
                            onClick={async () => {
                              setBusyKey(`dedup-${cand.id}`);
                              try {
                                await resolveDedupCandidateV1(cand.id, 'merge_keep_a');
                                pushToast('已合并并保留左版为主版本', 'accent');
                                await refetchDedup();
                                invalidateAll();
                              } finally {
                                setBusyKey('');
                              }
                            }}
                          >
                            <Check className="w-3 h-3" /> 留左合并（推荐）
                          </PrimaryCta>
                        ) : (
                          <GlassCapsule
                            size="sm"
                            disabled={busyKey === `dedup-${cand.id}`}
                            onClick={async () => {
                              setBusyKey(`dedup-${cand.id}`);
                              try {
                                await resolveDedupCandidateV1(cand.id, 'merge_keep_a');
                                pushToast('已合并并保留左版为主版本', 'accent');
                                await refetchDedup();
                                invalidateAll();
                              } finally {
                                setBusyKey('');
                              }
                            }}
                          >
                            留左合并
                          </GlassCapsule>
                        )}
                        {recKeep === 'b' ? (
                          <PrimaryCta
                            size="sm"
                            disabled={busyKey === `dedup-${cand.id}`}
                            onClick={async () => {
                              setBusyKey(`dedup-${cand.id}`);
                              try {
                                await resolveDedupCandidateV1(cand.id, 'merge_keep_b');
                                pushToast('已合并并保留右版为主版本', 'accent');
                                await refetchDedup();
                                invalidateAll();
                              } finally {
                                setBusyKey('');
                              }
                            }}
                          >
                            <Check className="w-3 h-3" /> 留右合并（推荐）
                          </PrimaryCta>
                        ) : (
                          <GlassCapsule
                            size="sm"
                            disabled={busyKey === `dedup-${cand.id}`}
                            onClick={async () => {
                              setBusyKey(`dedup-${cand.id}`);
                              try {
                                await resolveDedupCandidateV1(cand.id, 'merge_keep_b');
                                pushToast('已合并并保留右版为主版本', 'accent');
                                await refetchDedup();
                                invalidateAll();
                              } finally {
                                setBusyKey('');
                              }
                            }}
                          >
                            留右合并
                          </GlassCapsule>
                        )}
                        <GlassCapsule
                          size="sm"
                          disabled={busyKey === `dedup-${cand.id}`}
                          onClick={async () => {
                            setBusyKey(`dedup-${cand.id}`);
                            try {
                              await resolveDedupCandidateV1(cand.id, 'dismiss');
                              await refetchDedup();
                              invalidateAll();
                            } finally {
                              setBusyKey('');
                            }
                          }}
                        >
                          不是同一段
                        </GlassCapsule>
                      </div>
                    </div>
                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                      {([
                        ['a', '左版', cand.side_a],
                        ['b', '右版', cand.side_b],
                      ] as const).map(([sideKey, sideLabel, side]) => {
                        const isRec = recKeep === sideKey;
                        const frames = side.preview_frames ?? [];
                        const tsList = side.preview_timestamps ?? [];
                        return (
                          <div
                            key={sideKey}
                            className={`p-3 rounded-xl space-y-2 border ${
                              isRec
                                ? 'bg-emerald-500/[0.06] border-emerald-400/30'
                                : 'bg-black/25 border-[var(--stroke)]'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="text-white font-semibold truncate" title={side.title || side.file_name}>
                                {sideLabel}：{side.title || side.file_name || '未命名'}
                              </div>
                              {isRec ? (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/25 text-emerald-200 shrink-0">
                                  推荐保留
                                </span>
                              ) : null}
                            </div>
                            <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)] tabular-nums">
                              {side.duration_sec ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-white/[0.06] text-white">
                                  <Clock className="w-3 h-3 text-[var(--ink)]" />
                                  时长 {formatTime(side.duration_sec)}
                                </span>
                              ) : null}
                              {side.file_size ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-white/[0.06] text-white">
                                  <Film className="w-3 h-3 text-[var(--ink)]" />
                                  {formatBytes(side.file_size)}
                                </span>
                              ) : null}
                              {side.quality_label ? (
                                <span className="px-2 py-0.5 rounded-md bg-white/[0.05]">{side.quality_label}</span>
                              ) : null}
                              {side.fps && side.fps > 0 ? (
                                <span>{Math.round(side.fps)}fps</span>
                              ) : null}
                              {side.watermark_penalty && side.watermark_penalty > 0 ? (
                                <span className="px-1.5 py-0.5 rounded-md bg-amber-500/20 text-amber-200">疑似水印</span>
                              ) : null}
                            </div>
                            {side.file_name ? (
                              <div className="font-mono text-[10px] text-[var(--text-faint)] truncate" title={side.file_path}>
                                {side.file_name}
                              </div>
                            ) : null}
                            <div className="grid grid-cols-2 gap-1.5">
                              {frames.slice(0, 4).map((fr, fi) => (
                                <div key={fi} className="relative rounded-lg overflow-hidden bg-black/50">
                                  <img
                                    src={transport.resolveMediaUrl(fr)}
                                    alt=""
                                    loading="lazy"
                                    className="w-full aspect-video object-cover"
                                  />
                                  {tsList[fi] !== undefined ? (
                                    <span className="absolute bottom-1 right-1 px-1.5 py-0.5 rounded bg-black/75 text-[10px] text-white font-mono tabular-nums">
                                      {formatTime(tsList[fi])}
                                    </span>
                                  ) : null}
                                </div>
                              ))}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {/* Creator card grid (cn_selfie uses multi-image gallery cards; others keep avatar cards) */}
      {isLoading ? (
        creatorKind === 'cn_selfie' ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4 gap-4">
            {Array.from({ length: 6 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-[16/12] rounded-2xl" />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
            {Array.from({ length: 12 }).map((_, i) => (
              <SkeletonBlock key={i} className="aspect-[4/5] rounded-2xl" />
            ))}
          </div>
        )
      ) : creators.length === 0 ? (
        <EmptyGlassState
          title={searchQuery.trim() ? '没有找到匹配的创作者' : '还没有归集到创作者档案'}
          desc="可切换到「全部视频」浏览，或在扫描本地目录后自动归集创作者。"
        />
      ) : creatorKind === 'cn_selfie' ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4 gap-4">
          {creators.map((c: CreatorV1) => (
            <LocalInfluencerCard
              key={c.id}
              creator={c}
              isSubscribed={subscribedIds.has(c.id)}
              onSelect={setSelectedId}
            />
          ))}
          {unassignedTotal > 0 ? (
            <article
              onClick={() => setViewingUnassigned(true)}
              className="group glass-card overflow-hidden flex flex-col cursor-pointer border-dashed border-[rgba(var(--ink-rgb),0.45)] hover:border-[var(--accent)] transition-all min-w-0"
            >
              <div
                className="relative aspect-[16/10] w-full bg-[var(--card)] overflow-hidden flex flex-col items-center justify-center gap-2 text-center px-4"
                style={{
                  background:
                    'radial-gradient(circle at 25% 25%, rgba(var(--accent-rgb),0.16), transparent 65%)',
                }}
              >
                <PackageOpen className="w-10 h-10 text-[var(--ink)] opacity-85 group-hover:scale-105 transition-transform duration-300" />
                <div className="text-sm font-semibold text-white">未归属散片</div>
                <div className="text-[11px] text-[var(--text-dim)]">直接播放或一键归入已有网黄</div>
              </div>
              <div className="px-3.5 py-2.5 flex items-center justify-between gap-2 min-w-0 border-t border-[var(--stroke)]">
                <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[11px] font-medium tabular-nums shrink-0">
                  {unassignedTotal} 部孤片
                </span>
                <span className="text-[11px] text-[var(--text-dim)] group-hover:text-white transition-colors shrink-0">
                  查看散片 →
                </span>
              </div>
            </article>
          ) : null}
        </div>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {creators.map((c: CreatorV1) => {
            const img = c.avatar_url || c.preview_posters?.[0] || '';
            return (
              <div
                key={c.id}
                onClick={() => setSelectedId(c.id)}
                className="group glass-card p-3.5 flex flex-col items-center text-center gap-2.5 cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
              >
                <div className="relative w-24 h-24 rounded-full overflow-hidden border-2 border-[var(--stroke-hi)] group-hover:border-[var(--accent)] bg-white/[0.06] transition-colors shrink-0">
                  {img ? (
                    <img
                      src={transport.resolveMediaUrl(img)}
                      alt={c.name}
                      loading="lazy"
                      className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                    />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center text-xl font-bold text-[var(--ink)]">
                      {c.name.slice(0, 1).toUpperCase()}
                    </div>
                  )}
                </div>
                <div className="min-w-0 w-full space-y-1">
                  <div className="text-sm font-semibold text-white truncate" title={c.name}>
                    {c.name}
                  </div>
                  <div className="flex flex-wrap items-center justify-center gap-1.5 text-[11px]">
                    <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                      {c.item_count} 部
                    </span>
                    {subscribedIds.has(c.id) ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">追更中</span>
                    ) : null}
                    {c.open_duplicates > 0 ? (
                      <span className="px-1.5 py-0.5 rounded-full bg-amber-500/20 text-[var(--gold)] tabular-nums">
                        {c.open_duplicates} 重复
                      </span>
                    ) : null}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
      {renderSniffModal()}
    </div>
  );
};

/* =========================================================================
 * 纯净厂牌墙（欧美厂牌与欧美演员彻底分离）
 * ========================================================================= */
export const StudioWallView: React.FC<{
  contentType: string;
  searchQuery: string;
  onSelectStudio: (studio: string) => void;
}> = ({ contentType, searchQuery, onSelectStudio }) => {
  const { data, isLoading } = useQuery({
    queryKey: ['v1-category-studios', contentType, searchQuery.trim()],
    queryFn: () => fetchCategoryStudiosV1(contentType, searchQuery.trim(), 160),
  });
  const studios = data?.items ?? [];

  if (isLoading) {
    return (
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-4">
        {Array.from({ length: 8 }).map((_, i) => (
          <SkeletonBlock key={i} className="aspect-[16/9] rounded-2xl" />
        ))}
      </div>
    );
  }
  if (studios.length === 0) {
    return <EmptyGlassState title="暂无已识别厂牌" desc="可切回「全部影片」浏览，或等待元数据补齐厂牌信息。" />;
  }
  return (
    <div className="space-y-3">
      <div className="text-xs text-[var(--text-dim)] tabular-nums">共 {data?.total ?? studios.length} 个厂牌</div>
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-4">
        {studios.map((st: StudioCardV1) => {
          const cover = st.preview_posters?.[0] || '';
          return (
            <div
              key={st.studio}
              onClick={() => onSelectStudio(st.studio)}
              className="group relative aspect-[16/9] rounded-2xl overflow-hidden border border-[var(--stroke)] hover:border-[var(--accent)] cursor-pointer transition-all"
            >
              {cover ? (
                <img
                  src={transport.resolveMediaUrl(cover)}
                  alt={st.studio}
                  loading="lazy"
                  className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
                />
              ) : (
                <div className="w-full h-full bg-[var(--card)] flex items-center justify-center">
                  <Building2 className="w-8 h-8 text-[var(--text-faint)]" />
                </div>
              )}
              <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/30 to-transparent" />
              <div className="absolute bottom-3 left-3.5 right-3.5 flex items-end justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-sm font-bold text-white truncate pill-shadow-text">{st.studio}</div>
                  <div className="text-[11px] text-white/80 tabular-nums">{st.item_count} 部作品</div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
