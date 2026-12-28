import React, { useMemo, useState } from 'react';
import { useNavigate, useParams, useLocation, useNavigationType, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BadgeCheck,
  ChevronLeft,
  ChevronRight,
  Download,
  Search,
  ExternalLink,
  HardDrive,
  Heart,
  Image as ImageIcon,
  Layers,
  Pause,
  Play,
  Puzzle,
  Radar,
  RefreshCw,
  Shirt,
  Sparkles,
  Star,
  Trash2,
} from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { fetchActorStillsV1, fetchPlugins, fetchPoolItems, runPluginAction } from '@/api/averaV1';
import { ActorLocalCopyModal } from '@/components/actors/ActorLocalCopyModal';
import { ActorPoolBatchModal } from '@/components/actors/ActorPoolBatchModal';
import { ActorPluginBatchModal } from '@/components/plugins/ActorPluginBatchModal';
import {
  autoFetchActorGallery,
  bindActorSns,
  fetchActorCoActors,
  fetchActorGalleryState,
  fetchActorMediaPage,
  fetchActorPlotTags,
  fetchActorSeries,
  setActorRating,
  updateActorGallery,
  type GalleryPhoto,
  type NormalizedWardrobeItem,
  type WardrobeDimensionKey,
  fetchActorDetail,
  fetchActorSns,
  fetchActorWardrobeFull,
  fetchActorWardrobePeers,
  toggleActorFavorite,
  toggleRadarFollow,
} from '@/api/client';
import {
  controlPortraitTask,
  getPortraitTask,
  startPortraitTask,
  type PortraitTask,
  type PortraitTaskAction,
  type PortraitTaskState,
} from '@/api/warmup';
import { useApp } from '@/state/appStore';
import {
  AmbientBackdrop,
  GlassCapsule,
  GlassIconButton,
  SectionHeader,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { HorizontalScrollRail } from '@/components/ui/HorizontalScrollRail';
import { PosterCard } from '@/components/media/PosterCard';

import type { ActorDetail, MediaItem } from '@/types/amane';
import { useActorMotion, useStillReplay } from '@/components/ActorMotion';
import { GalleryDialog } from '@/components/overlays/GalleryDialog';

function ActorSocials({ id, links }: { id: number; links: NonNullable<ActorDetail['sns']> }) {
  const { pushToast, authUser } = useApp();
  const canBind = authUser?.role === 'admin' || authUser?.can_edit_meta === true;
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [url, setUrl] = useState('');
  const bind = useMutation({
    mutationFn: () => bindActorSns(id, url),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ['actor-sns', id] });
      setEditing(false);
      setUrl('');
      pushToast('官号已绑定', 'accent');
    },
    onError: err => pushToast(/[\u4e00-\u9fff]/.test(err.message) ? err.message : '官号未保存，请检查账号权限及服务版本', 'danger'),
  });
  return <>
    {links.filter(s => /^https?:\/\//i.test(s.url)).map(s => {
      const platform = s.platform?.toLowerCase();
      const label = ['twitter', 'x', 'x / twitter'].includes(platform) ? 'X / Twitter'
        : platform === 'instagram' ? 'Instagram' : ['minnano', 'wiki', 'wikipedia'].includes(platform) ? '公式百科'
        : s.label || s.platform || '主页';
      const handle = s.handle?.replace(/^@/, '') || s.url.split(/[?#]/)[0].split('/')[3];
      return (
        <a key={s.url} href={s.url} target="_blank" rel="noopener noreferrer"
          className="glass-capsule inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs max-w-full">
          {s.verified === 0 && <Search className="size-3" />}
          <span>{label}</span>
          {s.verified === 1 ? <span className="inline-flex items-center gap-1 text-[var(--ink)] font-semibold">
            {handle && ['twitter', 'x', 'instagram', 'x / twitter'].includes(platform) && `@${handle}`}<BadgeCheck className="size-3.5" aria-label="已核验" />
          </span> : s.verified !== 0 && <ExternalLink className="size-3 opacity-75" />}
        </a>
      );
    })}
    {canBind && <GlassCapsule size="sm" aria-expanded={editing} active={editing} disabled={bind.isPending || transport.isDemoMode()}
      onClick={() => setEditing(!editing)}>{editing ? '取消绑定' : '+ 绑定官号'}</GlassCapsule>}
    {canBind && editing && <form className="flex w-full gap-2" onSubmit={e => {
      e.preventDefault();
      if (!bind.isPending) bind.mutate();
    }}>
      <input autoFocus required type="url" aria-label="官号主页链接" placeholder="粘贴已核实的 X 或 Instagram 主页链接"
        className="min-w-0 flex-1 px-3 py-2 text-sm rounded-xl border border-[var(--stroke)] bg-white/5"
        disabled={bind.isPending} value={url} onChange={e => setUrl(e.target.value)} />
      <GlassCapsule type="submit" size="sm" disabled={bind.isPending || !url.trim()}>{bind.isPending ? '保存中…' : '确认绑定'}</GlassCapsule>
    </form>}
  </>;
}

const WARDROBE_DIM_META: Array<{ key: WardrobeDimensionKey; label: string; peerTitle: string }> = [
  { key: 'outfit', label: '穿搭', peerTitle: '还有谁也这么穿' },
  { key: 'look', label: '外观', peerTitle: '还有谁也有这造型' },
  { key: 'state', label: '状态', peerTitle: '还有谁也有这状态' },
  { key: 'scene', label: '场景', peerTitle: '还有谁也拍过这场景' },
  { key: 'angle', label: '视角', peerTitle: '还有谁也有这类镜头' },
];

function parseWardrobeDim(raw: string | null): WardrobeDimensionKey {
  return raw === 'outfit' || raw === 'look' || raw === 'state' || raw === 'scene' || raw === 'angle'
    ? raw
    : 'outfit';
}

function getWardrobeCandidateUrls(o: NormalizedWardrobeItem): string[] {
  const raw = [
    o.cover,
    ...(o.stills || []).flatMap((s) => [s.portrait_url, s.url]),
    ...(o.preview_urls || []),
    o.sample_url,
  ];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const u of raw) {
    const trimmed = typeof u === 'string' ? u.trim() : '';
    if (!trimmed) continue;
    const resolved = transport.resolveMediaUrl(trimmed)?.trim() || '';
    if (!resolved || seen.has(resolved)) continue;
    seen.add(resolved);
    out.push(resolved);
  }
  return out;
}

function OutfitAlbum({ outfit, actor, dimension, onClose }: {
  outfit: NormalizedWardrobeItem;
  actor: ActorDetail;
  dimension: WardrobeDimensionKey;
  media?: MediaItem[];
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const { openLightbox } = useApp();
  const items = outfit.stills;
  const title = `${actor.name} · ${outfit.name}（${items.length} 部）`;
  const grid = 'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3.5';
  const termIds = useMemo(() => {
    const out: string[] = [];
    if (outfit.term_id) out.push(outfit.term_id);
    for (const tid of outfit.term_ids || []) {
      if (tid && !out.includes(tid)) out.push(tid);
    }
    return out;
  }, [outfit.term_id, outfit.term_ids]);

  const { data: peersResp } = useQuery({
    queryKey: ['actor-wardrobe-peers', actor.id, dimension, outfit.name, termIds.join(',')],
    queryFn: () =>
      fetchActorWardrobePeers(actor.id, {
        group: dimension,
        termIds,
        name: outfit.name,
        limit: 16,
      }),
    enabled: actor.id > 0 && !transport.isDemoMode(),
    staleTime: 60_000,
  });

  const peerTitle = WARDROBE_DIM_META.find((m) => m.key === dimension)?.peerTitle || '还有谁也这么穿';
  const peers = peersResp?.actors ?? [];
  const resolvedTermIds = peersResp?.term_ids?.length ? peersResp.term_ids : termIds;
  const [brokenPeerUrls, setBrokenPeerUrls] = useState<Record<string, boolean>>({});
  const markPeerUrlBroken = React.useCallback((url: string) => {
    setBrokenPeerUrls((prev) => (prev[url] ? prev : { ...prev, [url]: true }));
  }, []);
  const [brokenStillImgUrls, setBrokenStillImgUrls] = useState<Record<string, boolean>>({});
  const markStillImgBroken = React.useCallback((url: string) => {
    setBrokenStillImgUrls((prev) => (prev[url] ? prev : { ...prev, [url]: true }));
  }, []);

  const openStyleWall = () => {
    const sp = new URLSearchParams({ tab: 'gallery', gv: dimension, gmode: 'actors', glabel: outfit.name });
    if (resolvedTermIds.length > 0) {
      sp.set('gterms', resolvedTermIds.slice(0, 4).join(','));
    }
    onClose();
    navigate(`/discover?${sp.toString()}`);
  };

  return (
    <GalleryDialog title={title} onClose={onClose}>
      <div className="space-y-6">
        <div className={grid}>
          {items.map((st, i) => {
            const stillCandidates = [st.portrait_url, st.url]
              .map((u) => (typeof u === 'string' && u.trim() ? transport.resolveMediaUrl(u.trim())?.trim() || '' : ''))
              .filter((u, idx, arr) => Boolean(u) && arr.indexOf(u) === idx);
            const activeSrc = stillCandidates.find((u) => !brokenStillImgUrls[u]) || '';
            return (
              <div
                key={st.still_key || `${st.metadata_id}-${i}`}
                className="group rounded-2xl overflow-hidden bg-white/[0.03] border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] transition-colors flex flex-col"
              >
                <button
                  type="button"
                  className="relative block aspect-[3/4] w-full overflow-hidden bg-[var(--soft)] cursor-pointer text-left"
                  onClick={() =>
                    openLightbox(
                      items.map((s) => ({
                        url: s.url || s.portrait_url || '',
                        title: `${s.number || outfit.name} · ${outfit.name}`,
                        subtitle: s.title || '',
                        metadataId: s.metadata_id > 0 ? s.metadata_id : undefined,
                        galleryTerms: outfit.term_id
                          ? [{ id: outfit.term_id, name: outfit.name, group: outfit.group }]
                          : undefined,
                      })),
                      i,
                    )
                  }
                >
                  {activeSrc ? (
                    <img
                      key={activeSrc}
                      ref={(img) => {
                        if (img && img.complete && img.naturalWidth === 0) {
                          queueMicrotask(() => markStillImgBroken(activeSrc));
                        }
                      }}
                      loading="lazy"
                      src={activeSrc}
                      alt={st.title || title}
                      className="size-full object-cover object-top transition-transform duration-500 group-hover:scale-105"
                      onLoad={(e) => {
                        if (e.currentTarget.naturalWidth === 0) markStillImgBroken(activeSrc);
                      }}
                      onError={() => markStillImgBroken(activeSrc)}
                    />
                  ) : (
                    <div
                      aria-hidden="true"
                      className="size-full flex flex-col items-center justify-center gap-2 pb-6 bg-gradient-to-br from-[rgba(var(--accent-rgb),0.22)] via-[#1B1624] to-[rgba(var(--ink-rgb),0.12)]"
                    >
                      <div className="w-11 h-11 rounded-2xl bg-white/[0.06] border border-white/[0.12] flex items-center justify-center text-[var(--ink)] shadow-inner">
                        <Sparkles className="w-5 h-5" />
                      </div>
                    </div>
                  )}
                  <div className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-black/85 via-black/30 to-transparent" />
                  <span className="absolute bottom-2 left-2.5 text-[11px] font-bold text-white pill-shadow-text tabular-nums">
                    {st.number || outfit.name}
                  </span>
                </button>
                <div className="px-2.5 py-2 flex items-center justify-between gap-2">
                  <span className="text-[11px] text-[var(--text-dim)] truncate flex-1" title={st.title || st.number}>
                    {st.title || st.number}
                  </span>
                  {st.metadata_id > 0 ? (
                    <button
                      type="button"
                      onClick={() => {
                        onClose();
                        navigate(`/item/${st.metadata_id}`);
                      }}
                      className="shrink-0 text-[11px] font-semibold text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      详情 →
                    </button>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>

        {(peers.length > 0 || resolvedTermIds.length > 0) ? (
          <div className="pt-4 border-t border-white/[0.08] space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-[var(--ink)]" />
                <span className="text-sm font-bold text-white">{peerTitle}</span>
                {peersResp?.total_actors ? (
                  <span className="text-xs text-[var(--text-dim)] tabular-nums">
                    共 {peersResp.total_actors} 位演员
                  </span>
                ) : null}
              </div>
              {resolvedTermIds.length > 0 ? (
                <button
                  type="button"
                  onClick={openStyleWall}
                  className="inline-flex items-center gap-0.5 text-xs font-medium text-[var(--ink)] hover:underline cursor-pointer"
                >
                  展开全部同款造型墙 <ChevronRight className="w-3.5 h-3.5" />
                </button>
              ) : null}
            </div>
            {peers.length > 0 ? (
              <HorizontalScrollRail ariaLabel={peerTitle} trackClassName="flex gap-3 pb-2">
                {peers.map((peer) => {
                  const coverCandidates = [peer.cover, peer.avatar]
                    .map((u) => (u?.trim() ? transport.resolveMediaUrl(u.trim()) : ''))
                    .filter((u, idx, arr) => Boolean(u) && arr.indexOf(u) === idx);
                  const coverUrl = coverCandidates.find((u) => !brokenPeerUrls[u]) || '';
                  return (
                    <button
                      key={`${peer.actor_id}-${peer.name}`}
                      type="button"
                      onClick={() => {
                        onClose();
                        if (peer.actor_id > 0) {
                          const sp = new URLSearchParams({
                            wardrobe: outfit.name,
                            wdim: dimension,
                          });
                          navigate(`/actors/${peer.actor_id}?${sp.toString()}`);
                        }
                      }}
                      className="group relative w-[112px] sm:w-[122px] aspect-[3/4] rounded-2xl overflow-hidden border border-white/15 hover:border-[rgba(var(--ink-rgb),0.6)] bg-[var(--soft)] shrink-0 text-left cursor-pointer transition-all"
                    >
                      {coverUrl ? (
                        <img
                          key={coverUrl}
                          ref={(img) => {
                            if (img && img.complete && img.naturalWidth === 0) {
                              queueMicrotask(() => markPeerUrlBroken(coverUrl));
                            }
                          }}
                          loading="lazy"
                          src={coverUrl}
                          alt={peer.name}
                          onLoad={(e) => {
                            if (e.currentTarget.naturalWidth === 0) markPeerUrlBroken(coverUrl);
                          }}
                          onError={() => markPeerUrlBroken(coverUrl)}
                          className="size-full object-cover object-top group-hover:scale-105 transition-transform duration-500"
                        />
                      ) : (
                        <div className="size-full flex items-center justify-center bg-white/[0.04] text-2xl font-bold text-[var(--text-faint)] pb-8">
                          {(peer.name || '?').slice(0, 1)}
                        </div>
                      )}
                      <div className="pointer-events-none absolute inset-x-0 bottom-0 h-20 bg-gradient-to-t from-black/92 via-black/40 to-transparent" />
                      <div className="absolute bottom-2 inset-x-2.5">
                        <div className="text-xs font-bold text-white truncate drop-shadow">{peer.name}</div>
                        <div className="text-[10.5px] text-[var(--ink)] font-medium tabular-nums">
                          {peer.film_count} 部
                        </div>
                      </div>
                    </button>
                  );
                })}
              </HorizontalScrollRail>
            ) : null}
          </div>
        ) : null}
      </div>
    </GalleryDialog>
  );
}

function ActorOverview({ text }: { text: string }) {
  const ref = React.useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [long, setLong] = useState(false);
  React.useLayoutEffect(() => {
    const el = ref.current;
    if (!el || expanded) return;
    const measure = () => setLong(el.scrollHeight > el.clientHeight + 1);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [text, expanded]);
  return (
    <div className="text-sm leading-relaxed text-[var(--text-dim)]">
      <p ref={ref} className={`whitespace-pre-line break-words ${expanded ? '' : 'line-clamp-3'}`}>{text}</p>
      {long && <button aria-expanded={expanded} className="mt-1 cursor-pointer text-[var(--ink)]"
        onClick={() => setExpanded(!expanded)}>{expanded ? '收起' : '展开完整简介'}</button>}
    </div>
  );
}

function ActorGallery({ id, name, avatars, activeLivePortrait }: { id: number; name: string; avatars?: string[]; activeLivePortrait?: string }) {
  const { openLightbox, pushToast, authUser } = useApp();
  const canEditGallery = !transport.isDemoMode() && (authUser?.role === 'admin' || Boolean(authUser?.can_edit_meta));
  const qc = useQueryClient();
  const input = React.useRef<HTMLInputElement>(null);
  const wasWarming = React.useRef(false);
  const [link, setLink] = useState('');
  const [adding, setAdding] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [broken, setBroken] = useState<Set<string>>(new Set());
  const [loadedUrls, setLoadedUrls] = useState<Record<string, boolean>>({});
  const markPhotoBroken = React.useCallback((url: string) => {
    setBroken((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  }, []);
  const markPhotoLoaded = React.useCallback((url: string) => {
    setLoadedUrls((prev) => (prev[url] ? prev : { ...prev, [url]: true }));
  }, []);
  const { data: galState, isError, refetch } = useQuery({
    queryKey: ['actor-gallery', id],
    queryFn: () => fetchActorGalleryState(id),
    refetchInterval: (q) => (q.state.data?.warming ? 1500 : false),
  });
  const data = galState?.photos ?? [];
  const warming = Boolean(galState?.warming);

  React.useEffect(() => {
    if (wasWarming.current && !warming) {
      void Promise.all(['actor', 'actor-sns', 'actor-wardrobe'].map(key => qc.invalidateQueries({ queryKey: [key, id] })));
    }
    wasWarming.current = warming;
  }, [warming, id, qc]);

  const refresh = () => {
    setBroken(new Set());
    return Promise.all(['actor-gallery', 'actor', 'actor-sns', 'actor-wardrobe'].map(key => qc.invalidateQueries({ queryKey: [key, id] })));
  };
  const autoFetch = useMutation({
    mutationFn: () => autoFetchActorGallery(id, 36),
    onSuccess: async ({ added, note }) => {
      await refresh();
      pushToast(note || (added > 0 ? `已补齐 ${added} 张写真` : '写真已是最新'), added > 0 ? 'accent' : 'info');
    },
    onError: () => pushToast('补图失败，请检查服务连接和代理设置后重试', 'danger'),
  });
  const edit = useMutation({
    mutationFn: (change: Parameters<typeof updateActorGallery>[1]) => updateActorGallery(id, change),
    onSuccess: async (_, change) => {
      if ('add' in change) { setAdding(false); setLink(''); }
      await refresh();
      pushToast('写真已更新', 'accent');
    },
    onError: (err) => pushToast(err.message || '写真更新失败，请检查图片和操作权限', 'danger'),
  });
  const visible = data.filter(p => p.url && !broken.has(p.url));
  const rawPhotos: GalleryPhoto[] = visible.length ? visible : (avatars || [])
    .filter(url => url && !broken.has(url)).map(url => ({ url }));
  const photos = useMemo(() => {
    if (!activeLivePortrait) return rawPhotos;
    const rest: GalleryPhoto[] = [];
    const matched: GalleryPhoto[] = [];
    for (const p of rawPhotos) {
      if (transport.resolveMediaUrl(p.url) === activeLivePortrait) matched.push(p);
      else rest.push(p);
    }
    return [...rest, ...matched];
  }, [rawPhotos, activeLivePortrait]);
  const shownPhotos = expanded ? photos : photos.slice(0, 12);
  const busy = edit.isPending || autoFetch.isPending || transport.isDemoMode();
  if (photos.length === 0 && !warming && !isError && !canEditGallery) return null;
  return (
    <section className="space-y-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <h2 className="font-bold text-lg text-white">写真</h2>
          {photos.length > 0 ? (
            <span className="px-2.5 py-0.5 rounded-full text-xs font-medium bg-[var(--soft)] text-[var(--ink)] tabular-nums">
              {photos.length} 张
            </span>
          ) : null}
          {warming ? (
            <span className="inline-flex items-center gap-1.5 text-xs text-[var(--text-dim)]">
              <RefreshCw className="size-3 animate-spin text-[var(--ink)]" /> 自动补齐中…
            </span>
          ) : null}
        </div>
        {canEditGallery ? (
          <div className="flex flex-wrap gap-2">
            <input ref={input} hidden type="file" accept="image/jpeg,image/png,image/webp"
              onChange={e => {
                const upload = e.target.files?.[0];
                e.target.value = '';
                if (upload) edit.mutate({ upload });
              }} />
            <GlassCapsule size="sm" disabled={busy || warming} onClick={() => autoFetch.mutate()}>
              <RefreshCw className={`size-3.5 ${autoFetch.isPending || warming ? 'animate-spin' : ''}`} />
              {autoFetch.isPending || warming ? '补齐中…' : '刷新'}
            </GlassCapsule>
            <GlassCapsule size="sm" disabled={busy} onClick={() => input.current?.click()}>
              <ImageIcon className="w-3.5 h-3.5" /> 上传
            </GlassCapsule>
            <GlassCapsule size="sm" active={adding} disabled={busy} onClick={() => setAdding(!adding)}>链接</GlassCapsule>
          </div>
        ) : null}
      </div>
      {isError && <GlassCapsule size="sm" onClick={() => void refetch()}>写真加载失败，点击重试</GlassCapsule>}
      {adding && (
        <form className="flex gap-2" onSubmit={e => {
          e.preventDefault();
          if (!busy && link.trim()) edit.mutate({ add: link.trim() });
        }}>
          <input autoFocus required type="url" pattern="https?://.+" value={link} onChange={e => setLink(e.target.value)}
            aria-label="图片链接" placeholder="https://…" className="min-w-0 flex-1 px-3 py-2 text-sm rounded-xl border border-[var(--stroke)] bg-white/5" />
          <GlassCapsule type="submit" disabled={busy || !link.trim()}>添加</GlassCapsule>
        </form>
      )}
      {shownPhotos.length > 0 ? (
        <div className="space-y-3">
          <div className="columns-2 sm:columns-3 md:columns-4 lg:columns-5 xl:columns-6 gap-2.5 [column-fill:_balance]">
            {shownPhotos.map((p, i) => {
              const isLoaded = Boolean(loadedUrls[p.url]);
              return (
                <div
                  key={p.raw_url || p.url}
                  className="group relative mb-2.5 break-inside-avoid rounded-2xl overflow-hidden border border-white/10 hover:border-[rgba(var(--ink-rgb),0.55)] bg-black/40 shadow-lg transition-all"
                >
                  <button
                    type="button"
                    className={[
                      'block w-full cursor-zoom-in',
                      isLoaded ? '' : 'aspect-[3/4] bg-white/[0.04] animate-pulse',
                    ].join(' ')}
                    onClick={() => openLightbox(photos.map(({ url }) => ({ url, title: name })), i)}
                  >
                    <img
                      ref={(img) => {
                        if (!img || !img.complete) return;
                        if (img.naturalWidth === 0) {
                          queueMicrotask(() => markPhotoBroken(p.url));
                        } else if (!isLoaded) {
                          queueMicrotask(() => markPhotoLoaded(p.url));
                        }
                      }}
                      loading="lazy"
                      src={transport.resolveMediaUrl(p.url)}
                      alt={`${name} 写真 ${i + 1}`}
                      className={[
                        'w-full object-cover object-top block transition-all duration-300 group-hover:scale-[1.03]',
                        isLoaded ? 'h-auto max-h-[420px] opacity-100' : 'h-full opacity-0',
                      ].join(' ')}
                      onLoad={(e) => {
                        if (e.currentTarget.naturalWidth === 0) {
                          markPhotoBroken(p.url);
                        } else {
                          markPhotoLoaded(p.url);
                        }
                      }}
                      onError={() => markPhotoBroken(p.url)}
                    />
                  </button>
                  {p.url.split('?')[0].toLowerCase().endsWith('.gif') ? (
                    <span className="pointer-events-none absolute bottom-2 left-2 px-1.5 py-0.5 rounded-full bg-black/65 backdrop-blur-md text-[10px] font-medium text-white/90">
                      动图
                    </span>
                  ) : null}
                  {canEditGallery ? (
                    <button aria-label="移除写真" disabled={busy}
                      onClick={async () => {
                        const { askConfirm } = await import('@/components/ui/ConfirmDialog');
                        if (await askConfirm({
                          title: '移除写真',
                          message: '确定移除这张写真吗？自动抓取的杂图将被屏蔽不再出现。',
                          confirmLabel: '确认移除',
                          danger: true,
                        })) edit.mutate({ remove: p.raw_url || p.url });
                      }}
                      className="absolute top-2 right-2 rounded-full bg-black/70 p-2 cursor-pointer md:opacity-0 group-hover:opacity-100 focus:opacity-100">
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  ) : null}
                </div>
              );
            })}
          </div>
          {photos.length > 12 && (
            <div className="flex justify-center">
              <GlassCapsule size="sm" onClick={() => setExpanded(prev => !prev)}>
                {expanded ? '收起' : `展开全部 ${photos.length} 张`}
              </GlassCapsule>
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
}

const MAX_VISIBLE_ACTOR_STILLS = 16;

const STILL_PLACEHOLDER_RE =
  /now[_\-\s]?printing|no[_\-\s]?image|no[_\-\s]?photo|coming[_\-\s]?soon|image[_\-\s]?not[_\-\s]?found|(?:^|[/_.-])(?:placeholder|default[_\-\s]?thumb)(?:$|[/_.-]|\.[a-z0-9]+)/i;

function isPlaceholderStillUrl(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return true;
  const checks = [trimmed];
  try {
    const decoded = decodeURIComponent(trimmed);
    if (decoded !== trimmed) checks.push(decoded);
  } catch {
    // ignore malformed URI sequences
  }
  return checks.some((u) => STILL_PLACEHOLDER_RE.test(u));
}

interface ActorStillTileProps {
  stillUrl: string;
  liveUrl?: string;
  ratio?: number;
  index: number;
  title?: string;
  onClick: () => void;
  onStillBroken: (url: string) => void;
  onLiveBroken?: (url: string) => void;
}

const ActorStillTile: React.FC<ActorStillTileProps> = ({
  stillUrl,
  liveUrl,
  ratio,
  index,
  title,
  onClick,
  onStillBroken,
  onLiveBroken,
}) => {
  const stillImgRef = React.useRef<HTMLImageElement | null>(null);
  const liveImgRef = React.useRef<HTMLImageElement | null>(null);
  const [liveLoadedSrc, setLiveLoadedSrc] = useState('');
  const safeRatio = typeof ratio === 'number' && Number.isFinite(ratio) && ratio > 0 ? ratio : 16 / 9;

  React.useEffect(() => {
    const img = stillImgRef.current;
    if (img && img.complete && (img.naturalWidth < 32 || img.naturalHeight < 32)) {
      onStillBroken(stillUrl);
    }
  }, [stillUrl, onStillBroken]);

  const replayUrl = useStillReplay(liveUrl, onLiveBroken);
  const shouldPlayLive = Boolean(replayUrl);
  const liveReady = Boolean(shouldPlayLive && liveUrl && liveLoadedSrc === liveUrl);

  React.useEffect(() => {
    if (!shouldPlayLive || !liveUrl) {
      setLiveLoadedSrc('');
      return;
    }
    const img = liveImgRef.current;
    if (img && img.complete) {
      if (img.naturalWidth >= 32 && img.naturalHeight >= 32) {
        setLiveLoadedSrc(liveUrl);
      } else {
        onLiveBroken?.(liveUrl);
      }
    }
  }, [shouldPlayLive, liveUrl, replayUrl, onLiveBroken]);

  return (
    <button
      data-still={index}
      type="button"
      onClick={onClick}
      title={title}
      style={{ aspectRatio: String(safeRatio) }}
      className="relative block w-full text-left break-inside-avoid glass-card bg-white/[0.04] overflow-hidden cursor-pointer group hover:border-[rgba(var(--ink-rgb),0.55)] transition-colors"
    >
      <img
        ref={stillImgRef}
        src={stillUrl}
        alt=""
        loading="lazy"
        decoding="async"
        onLoad={(e) => {
          if (e.currentTarget.naturalWidth < 32 || e.currentTarget.naturalHeight < 32) {
            onStillBroken(stillUrl);
          }
        }}
        onError={() => onStillBroken(stillUrl)}
        className="w-full h-full object-cover block group-hover:scale-[1.03] transition-transform duration-300 motion-reduce:transform-none"
      />
      {shouldPlayLive && liveUrl ? (
        <img
          ref={liveImgRef}
          data-motion="preview"
          key={replayUrl}
          src={replayUrl}
          alt=""
          decoding="async"
          onLoad={(e) => {
            if (e.currentTarget.naturalWidth < 32 || e.currentTarget.naturalHeight < 32) {
              onLiveBroken?.(liveUrl);
              return;
            }
            setLiveLoadedSrc(liveUrl);
          }}
          onError={() => onLiveBroken?.(liveUrl)}
          className={[
            'pointer-events-none absolute inset-0 w-full h-full object-cover transition-opacity duration-300 motion-reduce:transition-none',
            liveReady ? 'opacity-100' : 'opacity-0',
          ].join(' ')}
        />
      ) : null}
      {liveReady ? (
        <span className="pointer-events-none absolute bottom-2 left-2 z-10 inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-black/65 backdrop-blur-md border border-white/15 text-[10px] font-medium text-white/90">
          <span aria-hidden="true" className="w-1.5 h-1.5 rounded-full bg-[var(--accent-2)]" />
          作品预览
        </span>
      ) : null}
    </button>
  );
};

const PORTRAIT_POLL_MS = 4000;

const PORTRAIT_STATE_FALLBACK: Record<Exclude<PortraitTaskState, 'idle'>, string> = {
  pending: '动态肖像任务已排队',
  running: '正在从本地作品挑选动态肖像…',
  paused: '动态肖像任务已暂停',
  stopped: '动态肖像任务已停止',
  changed: '制作期间已更换头像',
  miss: '暂未从本地作品找到合适片段',
  error: '动态肖像生成失败',
  full: '后台任务队列已满，请稍后重试',
  ready: '动态肖像已就绪',
};

function isPermissionError(err: unknown): boolean {
  return err instanceof TransportError && (err.status === 401 || err.status === 403);
}

type WorkState = {
  workQ: string; workSort: string; workMark: string;
  workCoActor: { id: number; name: string } | null; top: number;
};
export const ActorDetailPage: React.FC = () => {
  const { id } = useParams();
  const { authUser } = useApp();
  const location = useLocation();
  const entry = location.state?.underlayKey ?? location.key;
  return <ActorDetail key={JSON.stringify([authUser?.local_scope ?? authUser?.id ?? authUser?.user_id, id, entry])} entry={entry} />;
};

const ActorDetail: React.FC<{ entry: string }> = ({ entry }) => {
  const { id } = useParams();
  const actorId = Number(id || 0);
  const navigate = useNavigate();
  const location = useLocation();
  const returnState = location.state as { returnTo?: string; returnLabel?: string } | null;
  const safeReturnTo =
    typeof returnState?.returnTo === 'string' &&
    returnState.returnTo.startsWith('/') &&
    !returnState.returnTo.startsWith('//')
      ? returnState.returnTo
      : '';
  const safeReturnLabel =
    typeof returnState?.returnLabel === 'string' ? returnState.returnLabel.trim() : '';
  const qc = useQueryClient();
  const { pushToast, openLightbox, lightbox, authUser, bossMode } = useApp();
  const authScopeKey = `${authUser?.local_scope ?? authUser?.id ?? authUser?.user_id ?? authUser?.username ?? 'guest'}:${authUser?.role ?? ''}:${Boolean(authUser?.can_edit_meta)}`;
  const portraitScopeKey = `${authScopeKey}:${actorId}`;
  const [searchParams, setSearchParams] = useSearchParams();
  const initialWardrobeDim = parseWardrobeDim(searchParams.get('wdim'));
  const [wardrobeDim, setWardrobeDim] = useState<WardrobeDimensionKey>(initialWardrobeDim);
  const [outfit, setOutfit] = useState(() => searchParams.get('wardrobe') || '');
  const [aliasesExpanded, setAliasesExpanded] = useState(false);
  const nav = useNavigationType();
  const returnKey = useMemo(() => ['performer-work-return', portraitScopeKey, entry], [portraitScopeKey, entry]);
  const [saved] = useState(() => nav === 'POP' && authUser ? qc.getQueryData<WorkState>(returnKey) : undefined);
  const [workQ, setWorkQ] = useState(saved?.workQ ?? '');
  const [workSort, setWorkSort] = useState(saved?.workSort ?? 'release');
  const [workMark, setWorkMark] = useState(saved?.workMark ?? '');
  const [workCoActor, setWorkCoActor] = useState<{ id: number; name: string } | null>(saved?.workCoActor ?? null);
  const [liveMotion, setLiveMotion] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('avera.livePortrait.enabled') !== '0';
    } catch {
      return true;
    }
  });
  const [brokenAvatarKey, setBrokenAvatarKey] = useState<string | null>(null);
  const [brokenLiveKey, setBrokenLiveKey] = useState<string | null>(null);
  const [loadedLiveToken, setLoadedLiveToken] = useState<string | null>(null);
  const [liveRetryNonce, setLiveRetryNonce] = useState(0);
  const [manualLiveActorKey, setManualLiveActorKey] = useState<string | null>(null);
  const [prefersReducedMotion, setPrefersReducedMotion] = useState<boolean>(() => {
    try {
      return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    } catch {
      return false;
    }
  });
  React.useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = (e: MediaQueryListEvent) => {
      setPrefersReducedMotion(e.matches);
      if (e.matches) setManualLiveActorKey(null);
    };
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);
  const [brokenStillUrls, setBrokenStillUrls] = useState<Set<string>>(() => new Set());
  const [brokenLiveUrls, setBrokenLiveUrls] = useState<Set<string>>(() => new Set());
  const [brokenCoActorUrls, setBrokenCoActorUrls] = useState<Record<string, boolean>>({});
  const markCoActorUrlBroken = React.useCallback((url: string) => {
    setBrokenCoActorUrls((prev) => (prev[url] ? prev : { ...prev, [url]: true }));
  }, []);
  const [brokenWardrobeImgUrls, setBrokenWardrobeImgUrls] = useState<Record<string, boolean>>({});
  const markWardrobeImgBroken = React.useCallback((url: string) => {
    setBrokenWardrobeImgUrls((prev) => (prev[url] ? prev : { ...prev, [url]: true }));
  }, []);
  React.useEffect(() => {
    setBrokenWardrobeImgUrls({});
  }, [actorId]);
  React.useEffect(() => {
    const nextOutfit = searchParams.get('wardrobe') || '';
    const nextDim = searchParams.get('wdim');
    setOutfit(nextOutfit);
    setWardrobeDim(parseWardrobeDim(nextDim));
    setAliasesExpanded(false);
    setBrokenAvatarKey(null);
    setBrokenLiveKey(null);
    setLoadedLiveToken(null);
    setManualLiveActorKey(null);
  }, [actorId, searchParams]);
  const [stillsSeed, setStillsSeed] = useState(0);
  React.useEffect(() => {
    setBrokenStillUrls(new Set());
    setBrokenLiveUrls(new Set());
  }, [actorId, stillsSeed]);
  const markStillBroken = React.useCallback((url: string) => {
    setBrokenStillUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  }, []);
  const markLiveBroken = React.useCallback((url: string) => {
    setBrokenLiveUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  }, []);
  const [activePluginAction, setActivePluginAction] = useState<{
    pluginId: string;
    actionId: string;
    label: string;
  } | null>(null);
  const pluginActionRunRef = React.useRef<{ scope: string; seq: number; pendingKey: string }>({
    scope: portraitScopeKey,
    seq: 0,
    pendingKey: '',
  });
  const [pendingPluginKey, setPendingPluginKey] = useState('');
  const [pluginActionReceipt, setPluginActionReceipt] = useState<{
    scopeKey: string;
    label: string;
    ok: boolean;
    text: string;
  } | null>(null);
  const [poolBatchOpen, setPoolBatchOpen] = useState(false);
  const [localCopyOpen, setLocalCopyOpen] = useState(false);
  React.useEffect(() => {
    setPoolBatchOpen(false);
    setLocalCopyOpen(false);
  }, [actorId]);

  const canBatchPool = !transport.isDemoMode() && Boolean(authUser);
  const isAdmin = authUser?.role === 'admin';
  const canBatchLocalCopy = !transport.isDemoMode() && isAdmin;

  const { data: actorPoolSummary } = useQuery({
    queryKey: ['actor-pool-pending-count', actorId, authUser?.id || 0],
    queryFn: () => fetchPoolItems({ actor_id: actorId, state: 'review', limit: 1 }),
    enabled: actorId > 0 && canBatchPool,
    staleTime: 30_000,
  });
  const actorPendingPoolCount = Number(actorPoolSummary?.total || 0);

  const { data: pluginsRes, error: pluginsError } = useQuery({
    queryKey: ['plugins-actor-mounts', authScopeKey],
    queryFn: fetchPlugins,
    enabled: !transport.isDemoMode(),
    staleTime: 0,
  });

  const actorPluginActions = useMemo(() => {
    if (isPermissionError(pluginsError)) return [];
    const out: Array<{
      pluginId: string;
      actionId: string;
      label: string;
      mode: 'batch' | 'single';
      version: string;
      requiresAdmin: boolean;
    }> = [];
    const seen = new Set<string>();
    for (const p of pluginsRes?.items || []) {
      if (!p.enabled || (p.status !== undefined && p.status !== 'loaded')) continue;
      const pluginId = String(p.id || p.plugin_id || '').trim();
      if (!pluginId) continue;
      const version = typeof p.version === 'string' ? p.version.trim() : '';
      for (const act of p.actions || []) {
        const requiresAdmin = Boolean(act.requires_admin);
        if (requiresAdmin && !isAdmin) continue;
        const actionId = String(act.id || '').trim();
        if (!actionId) continue;
        const mount = typeof act.mount === 'string' ? act.mount.trim() : '';
        const placement = typeof act.placement === 'string' ? act.placement.trim() : '';
        const mode: 'batch' | 'single' | null =
          mount === 'actor_detail' || placement === 'actor_detail'
            ? 'batch'
            : mount === 'actor' || placement === 'actor'
              ? 'single'
              : null;
        if (!mode) continue;
        const dedupKey = `${pluginId}:${actionId}`;
        if (seen.has(dedupKey)) continue;
        seen.add(dedupKey);
        out.push({
          pluginId,
          actionId,
          label: String(act.label || p.name || actionId).trim(),
          mode,
          version,
          requiresAdmin,
        });
      }
    }
    return out;
  }, [pluginsRes, pluginsError, isAdmin]);

  const saveLiveMotion = React.useCallback((enabled: boolean) => {
    setLiveMotion(enabled);
    try { window.localStorage.setItem('avera.livePortrait.enabled', enabled ? '1' : '0'); } catch {}
  }, []);

  const [isPageVisible, setIsPageVisible] = useState<boolean>(() =>
    typeof document === 'undefined' ? true : document.visibilityState !== 'hidden',
  );
  React.useEffect(() => {
    if (typeof document === 'undefined') return;
    const onVis = () => setIsPageVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, []);

  const requestScope = React.useRef<{ key: string; pending: boolean; manual: boolean; refreshed: string }>({
    key: portraitScopeKey, pending: false, manual: false, refreshed: '',
  });
  const [busyScope, setBusyScope] = useState('');
  const [deniedScope, setDeniedScope] = useState('');
  const [localPortraitError, setLocalPortraitError] = useState<{ scopeKey: string; message: string } | null>(null);
  const isPortraitOpPending = busyScope === portraitScopeKey;
  const portraitForbidden = deniedScope === portraitScopeKey;
  React.useLayoutEffect(() => {
    const current = { key: portraitScopeKey, pending: false, manual: false, refreshed: '' };
    requestScope.current = current;
    setBusyScope('');
    setDeniedScope('');
    setLocalPortraitError(null);
    const nextSeq = pluginActionRunRef.current.seq + 1;
    pluginActionRunRef.current = { scope: portraitScopeKey, seq: nextSeq, pendingKey: '' };
    setPendingPluginKey('');
    setPluginActionReceipt(null);
    setActivePluginAction(null);
    return () => {
      current.key = '';
      pluginActionRunRef.current.scope = '';
      pluginActionRunRef.current.pendingKey = '';
    };
  }, [portraitScopeKey]);

  const { data: actor, isLoading } = useQuery({
    queryKey: ['actor', actorId],
    queryFn: () => fetchActorDetail(actorId),
    enabled: actorId > 0,
  });

  const runSinglePluginAction = async (pa: (typeof actorPluginActions)[number]) => {
    if (transport.isDemoMode() || !actor) return;
    if (actor.id && actorId > 0 && actor.id !== actorId) return;
    if (pa.requiresAdmin && !isAdmin) return;
    const actionKey = `${pa.pluginId}:${pa.actionId}`;
    if (pluginActionRunRef.current.pendingKey) return;
    const runScope = portraitScopeKey;
    const runSeq = pluginActionRunRef.current.seq + 1;
    pluginActionRunRef.current = { scope: runScope, seq: runSeq, pendingKey: actionKey };
    const isCurrent = () =>
      pluginActionRunRef.current.scope === runScope && pluginActionRunRef.current.seq === runSeq;
    setPendingPluginKey(actionKey);
    setPluginActionReceipt(null);

    const payload = {
      actor_id: actor.id,
      actor_name: actor.name,
      name: actor.name,
      aliases: Array.isArray(actor.aliases) ? actor.aliases : [],
    };
    const rawUserId = authUser?.id ?? authUser?.user_id;
    const expectedUserId = typeof rawUserId === 'number' ? rawUserId : Number(rawUserId);
    const expected =
      pa.version && Number.isFinite(expectedUserId) && expectedUserId > 0
        ? { expected_version: pa.version, expected_user_id: expectedUserId }
        : undefined;

    try {
      const res = await runPluginAction(pa.pluginId, pa.actionId, payload, expected);
      if (!isCurrent()) return;
      const resObj = res && typeof res === 'object' ? res : null;
      const resultObj =
        resObj && resObj.result && typeof resObj.result === 'object' && !Array.isArray(resObj.result)
          ? (resObj.result as Record<string, unknown>)
          : null;
      const outerSummary = typeof resObj?.summary === 'string' ? resObj.summary.trim() : '';
      const innerSummary = typeof resultObj?.summary === 'string' ? resultObj.summary.trim() : '';
      const rawSummary = outerSummary || innerSummary;
      const summary = rawSummary.length > 200 ? `${rawSummary.slice(0, 200)}…` : rawSummary;
      const explicitFailure =
        !resObj ||
        resObj.ok === false ||
        (resObj.ok !== undefined && resObj.ok !== true) ||
        resultObj?.ok === false ||
        (resultObj !== null && resultObj.ok !== undefined && resultObj.ok !== true);

      if (!explicitFailure && summary) {
        setPluginActionReceipt({ scopeKey: runScope, label: pa.label, ok: true, text: summary });
        pushToast(summary, 'accent');
      } else if (explicitFailure) {
        const text = summary || '插件动作未完成';
        setPluginActionReceipt({ scopeKey: runScope, label: pa.label, ok: false, text });
        pushToast(summary ? `${pa.label}未完成：${summary}` : `${pa.label}未完成`, 'danger');
      } else {
        setPluginActionReceipt({ scopeKey: runScope, label: pa.label, ok: false, text: '插件未返回结果' });
        pushToast('插件未返回结果', 'danger');
      }
    } catch (err) {
      if (!isCurrent()) return;
      const status = err instanceof TransportError ? err.status : 0;
      if (status === 401 || status === 403 || status === 404 || status === 409) {
        void qc.invalidateQueries({ queryKey: ['plugins-actor-mounts'] });
      }
      const errorText =
        status === 401
          ? '登录状态已失效，请重新登录后重试'
          : status === 403
            ? '无权限执行该插件动作'
            : status === 404
              ? '插件动作不可用，请刷新后重试'
              : status === 409
                ? '插件状态已变更，请刷新后重试'
                : '插件动作执行失败，请稍后重试';
      setPluginActionReceipt({ scopeKey: runScope, label: pa.label, ok: false, text: errorText });
      pushToast(errorText, 'danger');
    } finally {
      if (isCurrent()) {
        pluginActionRunRef.current.pendingKey = '';
        setPendingPluginKey('');
      }
    }
  };

  const canManageLivePortrait = Boolean(actor?.can_generate_live_portrait) && !transport.isDemoMode();
  const portraitTaskKey = ['actor-live-portrait-task', actorId, authScopeKey] as const;
  const portraitTaskQuery = useQuery<PortraitTask>({
    queryKey: portraitTaskKey,
    queryFn: async ({ signal }) => {
      const task = await getPortraitTask(actorId);
      if (signal.aborted || (task.actor_id != null && task.actor_id !== actorId)) {
        throw new Error('未取得该演员的动态肖像进度');
      }
      return task;
    },
    enabled: actorId > 0 && canManageLivePortrait && !portraitForbidden && !isPortraitOpPending && isPageVisible,
    staleTime: 0,
    retry: false,
    refetchOnMount: 'always',
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchIntervalInBackground: false,
    refetchInterval: ({ state }) => {
      if (state.error || !isPageVisible || portraitForbidden || isPortraitOpPending) return false;
      return state.data?.state === 'pending' || state.data?.state === 'running' ? PORTRAIT_POLL_MS : false;
    },
  });
  const portraitTask = canManageLivePortrait && !portraitForbidden ? portraitTaskQuery.data : undefined;
  React.useEffect(() => {
    if (isPermissionError(portraitTaskQuery.error)) setDeniedScope(portraitScopeKey);
  }, [portraitTaskQuery.error, portraitScopeKey]);

  React.useEffect(() => {
    if (!portraitTask || portraitTaskQuery.isError || isPortraitOpPending) return;
    const view = requestScope.current;
    if (view.key !== portraitScopeKey) return;
    if (portraitTask.state === 'pending' || portraitTask.state === 'running') {
      view.refreshed = '';
      return;
    }
    const ownRequest = view.manual;
    if (portraitTask.state !== 'paused') view.manual = false;
    if (portraitTask.state !== 'ready' && portraitTask.state !== 'changed') return;
    const revision = `${portraitTask.state}:${portraitTask.updated ?? ''}`;
    if (view.refreshed === revision) return;
    view.refreshed = revision;
    void qc.invalidateQueries({ queryKey: ['actor', actorId] });
    void qc.invalidateQueries({ queryKey: ['actors'] });
    setBrokenLiveKey(null);
    setLoadedLiveToken(null);
    setLiveRetryNonce((n) => n + 1);
    if (portraitTask.state === 'ready' && !portraitTask.auto && ownRequest) {
      if (prefersReducedMotion) setManualLiveActorKey(String(actorId));
      else saveLiveMotion(true);
    }
  }, [portraitTask, portraitTaskQuery.isError, isPortraitOpPending, portraitScopeKey, actorId, qc,
      prefersReducedMotion, saveLiveMotion]);

  const runPortraitAction = async (kind: 'start' | PortraitTaskAction, regenerate?: boolean) => {
    const view = requestScope.current;
    const current = () => requestScope.current === view && view.key === portraitScopeKey;
    if (!current() || view.pending || !canManageLivePortrait || portraitForbidden) return;
    view.pending = true;
    setBusyScope(portraitScopeKey);
    setLocalPortraitError(null);
    try {
      // A pre-action GET can finish after the POST. Cancel its cache update
      // and keep this query suspended until the action has actually settled.
      await qc.cancelQueries({ queryKey: portraitTaskKey });
      if (!current()) return;
      const result = kind === 'start'
        ? await startPortraitTask(actorId, Boolean(regenerate))
        : await controlPortraitTask(actorId, kind);
      if (!current() || (result.actor_id != null && result.actor_id !== actorId)) return;
      if (kind === 'start') {
        view.manual = result.ok;
        view.refreshed = '';
      }
      // Queue saturation isn't persisted by the server. Keep that explanation
      // visible even when the next GET correctly returns an old task or idle.
      if (!result.ok) {
        setLocalPortraitError({ scopeKey: portraitScopeKey, message: result.message || '目前无法开始，请稍后再试。' });
      } else {
        qc.setQueryData(portraitTaskKey, result);
      }
    } catch (err) {
      if (!current()) return;
      if (isPermissionError(err)) setDeniedScope(portraitScopeKey);
      else setLocalPortraitError({ scopeKey: portraitScopeKey, message: '暂时没能确认操作结果，请刷新进度。' });
    } finally {
      if (current()) {
        view.pending = false;
        setBusyScope('');
      }
    }
  };

  const {
    data: mediaPages,
    isPending: worksPending,
    isFetching: worksFetching,
    isError: worksError,
    refetch: refetchWorks,
    fetchNextPage: fetchMoreWorks,
    hasNextPage: hasMoreWorks,
    isFetchingNextPage: loadingMoreWorks,
  } = useInfiniteQuery({
    queryKey: ['actor-media', actorId, authScopeKey, workQ, workSort, workMark, workCoActor?.id],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchActorMediaPage(actorId, {
        offset: pageParam,
        limit: 36,
        sort: workSort,
        order: 'desc',
        q: workQ || undefined,
        marks: workMark ? [workMark] : undefined,
        coActorId: workCoActor?.id,
      }),
    getNextPageParam: (last, all) => {
      const loaded = all.reduce((s, p) => s + p.items.length, 0);
      return loaded < last.total ? loaded : undefined;
    },
    enabled: actorId > 0,
  });
  const media = useMemo(() => (mediaPages?.pages ?? []).flatMap((p) => p.items), [mediaPages]);
  const hasWorksResponse = Boolean(mediaPages && mediaPages.pages.length > 0);
  const worksTotal = hasWorksResponse ? (mediaPages?.pages?.[0]?.total ?? media.length) : null;
  const worksLoadingInitial = actorId > 0 && !hasWorksResponse && (worksPending || worksFetching);
  const restored = React.useRef(false);
  React.useLayoutEffect(() => {
    if (!hasWorksResponse || !actor || restored.current) return;
    restored.current = true;
    if (saved?.top) window.scrollTo(0, saved.top);
  }, [hasWorksResponse, actor, saved]);
  React.useLayoutEffect(() => {
    if (!authUser) return;
    const save = () => qc.setQueryData<WorkState>(returnKey, {
      workQ, workSort, workMark, workCoActor, top: window.scrollY,
    });
    save();
    window.addEventListener('scroll', save, { passive: true });
    return () => window.removeEventListener('scroll', save);
  }, [workQ, workSort, workMark, workCoActor, returnKey, qc, authUser]);
  const hasActiveWorkFilter = Boolean(workQ.trim() || workMark || workCoActor);

  const { data: actorSeries = [] } = useQuery({
    queryKey: ['actor-series', actorId],
    queryFn: () => fetchActorSeries(actorId, 24),
    enabled: actorId > 0,
  });

  const showGallery = !!actor && !['male', 'm', '男'].includes(String(actor.gender || '').trim().toLowerCase());
  const { data: wardrobeBundle, isError: wardrobeError, refetch: reloadWardrobe } = useQuery({
    queryKey: ['actor-wardrobe', actorId],
    queryFn: () => fetchActorWardrobeFull(actorId),
    enabled: actorId > 0 && showGallery,
  });
  const wardrobeDims = useMemo(
    () => wardrobeBundle?.dimensions ?? { outfit: [], look: [], state: [], scene: [], angle: [] },
    [wardrobeBundle],
  );
  const visibleWardrobeByDim = useMemo(
    () => ({
      outfit: wardrobeDims.outfit
        .map((o) => ({ item: o, candidates: getWardrobeCandidateUrls(o) }))
        .filter((entry) => entry.candidates.length > 0),
      look: wardrobeDims.look
        .map((o) => ({ item: o, candidates: getWardrobeCandidateUrls(o) }))
        .filter((entry) => entry.candidates.length > 0),
      state: wardrobeDims.state
        .map((o) => ({ item: o, candidates: getWardrobeCandidateUrls(o) }))
        .filter((entry) => entry.candidates.length > 0),
      scene: wardrobeDims.scene
        .map((o) => ({ item: o, candidates: getWardrobeCandidateUrls(o) }))
        .filter((entry) => entry.candidates.length > 0),
      angle: wardrobeDims.angle
        .map((o) => ({ item: o, candidates: getWardrobeCandidateUrls(o) }))
        .filter((entry) => entry.candidates.length > 0),
    }),
    [wardrobeDims],
  );
  const availableWardrobeDims = useMemo(
    () => WARDROBE_DIM_META.filter((d) => visibleWardrobeByDim[d.key].length > 0),
    [visibleWardrobeByDim],
  );
  const activeWardrobeDim: WardrobeDimensionKey = availableWardrobeDims.some((d) => d.key === wardrobeDim)
    ? wardrobeDim
    : (availableWardrobeDims[0]?.key ?? 'outfit');
  const wardrobe = wardrobeDims[activeWardrobeDim] ?? [];
  const visibleWardrobe = visibleWardrobeByDim[activeWardrobeDim];

  const { data: actorPlotTags = [] } = useQuery({
    queryKey: ['actor-plot-tags', actorId],
    queryFn: () => fetchActorPlotTags(actorId, 12),
    enabled: actorId > 0 && !transport.isDemoMode(),
    staleTime: 60_000,
  });

  const { data: sns = [], isError: snsError, refetch: reloadSns } = useQuery({
    queryKey: ['actor-sns', actorId],
    queryFn: () => fetchActorSns(actorId),
    enabled: actorId > 0,
  });

  const { data: coActors = [] } = useQuery({
    queryKey: ['actor-co', actorId],
    queryFn: () => fetchActorCoActors(actorId),
    enabled: actorId > 0,
  });

  const { data: actorStills = [], isFetching: stillsLoading } = useQuery({
    queryKey: ['actor-stills', actorId, stillsSeed],
    queryFn: () => fetchActorStillsV1(actorId, 24),
    enabled: actorId > 0 && !transport.isDemoMode(),
  });

  const normalizedStills = useMemo(() => {
    const seen = new Set<string>();
    const out: Array<{
      rawUrl: string;
      stillUrl: string;
      mid: number;
      liveUrl: string;
      ratio: number;
    }> = [];
    for (const st of actorStills) {
      const rawUrl = String(st.url || st.image || '').trim();
      if (!rawUrl || isPlaceholderStillUrl(rawUrl)) continue;
      const stillUrl = transport.resolveMediaUrl(rawUrl)?.trim() || '';
      if (!stillUrl || isPlaceholderStillUrl(stillUrl) || seen.has(stillUrl) || brokenStillUrls.has(stillUrl)) {
        continue;
      }
      seen.add(stillUrl);
      const mid = Number(st.metadata_id || st.item_id || st.id || 0);
      const liveCandidates = [
        typeof st.live_cover_wide === 'string' ? st.live_cover_wide : '',
        typeof st.live_cover === 'string' ? st.live_cover : '',
      ];
      let liveUrl = '';
      for (const cand of liveCandidates) {
        const trimmed = cand.trim();
        if (!trimmed || isPlaceholderStillUrl(trimmed)) continue;
        const resolved = transport.resolveMediaUrl(trimmed)?.trim() || '';
        if (!resolved || isPlaceholderStillUrl(resolved) || brokenLiveUrls.has(resolved)) continue;
        liveUrl = resolved;
        break;
      }
      const rawRatio = Number(st.ratio);
      const ratio = Number.isFinite(rawRatio) && rawRatio > 0 ? rawRatio : 16 / 9;
      out.push({ rawUrl, stillUrl, mid, liveUrl, ratio });
    }
    return out;
  }, [actorStills, brokenStillUrls, brokenLiveUrls]);

  const visibleStills = useMemo(
    () => normalizedStills.slice(0, MAX_VISIBLE_ACTOR_STILLS),
    [normalizedStills],
  );

  const hasLiveStillCandidate = useMemo(
    () => visibleStills.some((s) => Boolean(s.liveUrl)),
    [visibleStills],
  );

  const allowStillMotion = liveMotion && !prefersReducedMotion;

  const { setWall, active: liveStillIndices } = useActorMotion(visibleStills, allowStillMotion && !lightbox);

  // 生涯年份/年龄出品分布曲线
  const careerBars = useMemo(() => {
    const birthYear = actor?.birthday ? Number(String(actor.birthday).slice(0, 4)) : 0;
    const byYear = new Map<number, number>();
    for (const m of media) {
      const y = Number(String(m.release || m.release_date || '').slice(0, 4));
      if (y >= 1995 && y <= 2035) {
        byYear.set(y, (byYear.get(y) || 0) + 1);
      }
    }
    const entries = [...byYear.entries()].sort((a, b) => a[0] - b[0]);
    const maxCnt = Math.max(1, ...entries.map((e) => e[1]));
    return entries.map(([year, count]) => ({
      year,
      count,
      age: birthYear >= 1960 && year >= birthYear ? year - birthYear : null,
      pct: Math.max(14, Math.round((count / maxCnt) * 100)),
    }));
  }, [media, actor?.birthday]);

  if (isLoading && !actor) {
    return (
      <div aria-busy="true" aria-label="正在打开演员资料" className="space-y-5">
        <div className="glass-card p-5 flex gap-5">
          <SkeletonBlock className="w-1/3 max-w-52 aspect-[3/4] rounded-2xl" />
          <div className="grow space-y-4 pt-3">
            <SkeletonBlock className="h-7 w-2/3" />
            <SkeletonBlock className="h-4 w-1/3" />
            <SkeletonBlock className="h-16" />
          </div>
        </div>
        <div className="grid grid-cols-3 sm:grid-cols-5 gap-3">
          {Array.from({ length: 5 }, (_, i) => <SkeletonBlock key={i} className="aspect-[3/4]" />)}
        </div>
      </div>
    );
  }

  if (!actor) return <GlassCapsule onClick={() => void qc.invalidateQueries({ queryKey: ['actor', actorId] })}>演员档案暂不可用，点击重试</GlassCapsule>;
  const livePortrait = actor.live_portrait ? transport.resolveMediaUrl(actor.live_portrait) : '';
  // Older libraries can return the animated portrait as the only avatar.
  // Never load that URL as the static layer when motion is turned off.
  const staticPhoto = [actor.avatar, ...(actor.avatars || []), actor.image]
    .find((url) => url && transport.resolveMediaUrl(url) !== livePortrait);
  const avatar = staticPhoto ? transport.resolveMediaUrl(staticPhoto) : '';
  const avatarKey = avatar ? `${actorId}:${avatar}` : '';
  const liveKey = livePortrait ? `${actorId}:${livePortrait}` : '';
  const hasStaticAvatar = Boolean(avatar && brokenAvatarKey !== avatarKey);
  const liveBroken = Boolean(liveKey && brokenLiveKey === liveKey);
  const manualLive = manualLiveActorKey === String(actorId);
  const liveLoadToken = liveKey ? `${liveKey}:${liveRetryNonce}` : '';
  const liveReady = Boolean(liveLoadToken && loadedLiveToken === liveLoadToken);
  const avatarInitial = Array.from(actor.name?.trim() || '')[0]?.toUpperCase() || '?';
  const showLiveHero = Boolean(livePortrait && (prefersReducedMotion ? manualLive : liveMotion) && !liveBroken);
  const togglePortraitMotion = () => {
    const next = !showLiveHero;
    if (next) {
      setBrokenLiveKey(null);
      setLoadedLiveToken(null);
      setLiveRetryNonce((n) => n + 1);
    }
    if (prefersReducedMotion) setManualLiveActorKey(next ? String(actorId) : null);
    else saveLiveMotion(next);
  };
  const measurements = actor.measurements || [actor.bust && `B${actor.bust}`, actor.waist && `W${actor.waist}`, actor.hip && `H${actor.hip}`].filter(Boolean).join('-');
  const selected = wardrobe.find(w => w.name === outfit);
  const overview = actor.overview || actor.bio;
  const canOpenAvatar = Boolean((hasStaticAvatar && staticPhoto) || (showLiveHero && actor.live_portrait));
  const openHeroAvatar = () => {
    const items: Array<{ url: string; title: string }> = [];
    const seen = new Set<string>();
    const pushUrl = (u?: string) => {
      if (!u) return;
      const resolved = transport.resolveMediaUrl(u);
      if (!resolved || seen.has(resolved)) return;
      seen.add(resolved);
      items.push({ url: u, title: actor.name });
    };
    if (showLiveHero && actor.live_portrait) pushUrl(actor.live_portrait);
    if (hasStaticAvatar && staticPhoto) pushUrl(staticPhoto);
    if (items.length > 0) openLightbox(items, 0);
  };
  const portraitTaskState = portraitTask?.state;
  const isPortraitActive = portraitTaskState === 'pending' || portraitTaskState === 'running';
  const isManualPortraitActive = Boolean(isPortraitActive && !portraitTask?.auto);
  const activeLocalPortraitError =
    localPortraitError?.scopeKey === portraitScopeKey ? localPortraitError.message : '';
  const portraitPollErrorMessage =
    canManageLivePortrait &&
    !portraitForbidden &&
    portraitTaskQuery.isError &&
    !isPermissionError(portraitTaskQuery.error)
      ? '未能取得最新进度，请检查连接后重试。'
      : '';
  const portraitTaskMessage =
    portraitTaskState && portraitTaskState !== 'idle'
      ? portraitTask?.message?.trim() || PORTRAIT_STATE_FALLBACK[portraitTaskState]
      : '';
  const portraitErrorNote = activeLocalPortraitError || portraitPollErrorMessage;
  const showPortraitStatus =
    canManageLivePortrait &&
    !portraitForbidden &&
    Boolean(portraitTaskMessage || portraitErrorNote);
  const canRetryPortraitTask =
    portraitTaskState === 'stopped' ||
    portraitTaskState === 'miss' ||
    portraitTaskState === 'error' ||
    portraitTaskState === 'full';

  return (
    <div className="space-y-9">
      <AmbientBackdrop />

      {/* 演员头部档案卡 */}
      <div className="glass-card p-6 md:p-8 flex flex-col md:flex-row items-start md:items-center gap-6 relative overflow-hidden">
        <div className="group/hero relative w-28 aspect-[3/4] md:w-44 rounded-3xl overflow-hidden border border-[var(--stroke-hi)] shrink-0 shadow-2xl bg-black/40">
          {canOpenAvatar ? (
            <button
              type="button"
              onClick={openHeroAvatar}
              aria-label={`查看 ${actor.name} 头像大图`}
              className="absolute inset-0 w-full h-full cursor-zoom-in text-left"
            >
              {hasStaticAvatar ? (
                <img
                  key={avatarKey}
                  src={avatar}
                  alt={actor.name}
                  onLoad={(e) => {
                    if (e.currentTarget.naturalWidth === 0) setBrokenAvatarKey(avatarKey);
                  }}
                  onError={() => setBrokenAvatarKey(avatarKey)}
                  className="w-full h-full object-cover object-top"
                />
              ) : (
                <div
                  aria-hidden="true"
                  className="w-full h-full flex items-center justify-center bg-white/[0.04] text-3xl md:text-5xl font-semibold text-[var(--text-faint)] select-none"
                >
                  {avatarInitial}
                </div>
              )}
              {showLiveHero ? (
                <img
                  key={liveLoadToken}
                  src={livePortrait}
                  alt={actor.name}
                  onLoad={() => setLoadedLiveToken(liveLoadToken)}
                  onError={() => {
                    setLoadedLiveToken((prev) => (prev === liveLoadToken ? null : prev));
                    setBrokenLiveKey(liveKey);
                  }}
                  className={`absolute inset-0 w-full h-full object-cover object-top transition-opacity duration-200 motion-reduce:transition-none ${liveReady ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}
                />
              ) : null}
            </button>
          ) : (
            <div
              aria-hidden="true"
              className="w-full h-full flex items-center justify-center bg-white/[0.04] text-3xl md:text-5xl font-semibold text-[var(--text-faint)] select-none"
            >
              {avatarInitial}
            </div>
          )}
          {livePortrait ? (
            <div className="absolute inset-x-1.5 md:inset-x-2 bottom-2 z-10 flex items-center justify-between gap-1">
              <button
                type="button"
                onClick={togglePortraitMotion}
                title={showLiveHero ? '切换为静态头像' : '切换为动态肖像'}
                className="px-1.5 md:px-2 py-0.5 rounded-full bg-black/65 backdrop-blur-md border border-white/15 text-[10px] font-medium text-white/95 inline-flex items-center gap-1 whitespace-nowrap shrink-0 cursor-pointer hover:bg-black/80"
              >
                {showLiveHero ? <Pause className="w-2.5 h-2.5 shrink-0 text-[var(--accent)]" /> : <Play className="w-2.5 h-2.5 shrink-0 text-[var(--accent)]" />}
                {showLiveHero ? '动态' : '静态'}
              </button>
              {canManageLivePortrait && !portraitForbidden ? (
                <button
                  type="button"
                  disabled={isPortraitOpPending || isManualPortraitActive}
                  onClick={() => void runPortraitAction('start', true)}
                  title="从本地作品重选清晰正脸片段"
                  aria-label="换一帧"
                  className="relative px-1.5 py-1 md:px-2 md:py-0.5 rounded-full bg-black/65 backdrop-blur-md border border-white/15 text-[10px] font-medium text-white/90 inline-flex items-center gap-1 whitespace-nowrap shrink-0 cursor-pointer hover:bg-black/80 md:opacity-0 group-hover/hero:opacity-100 focus:opacity-100 transition-opacity disabled:opacity-60"
                >
                  <RefreshCw className={`w-2.5 h-2.5 shrink-0 ${isPortraitOpPending || isPortraitActive ? 'animate-spin motion-reduce:animate-none' : ''}`} />
                  <span className="sr-only md:not-sr-only md:whitespace-nowrap">换一帧</span>
                </button>
              ) : null}
            </div>
          ) : canManageLivePortrait && !portraitForbidden ? (
            <button
              type="button"
              disabled={isPortraitOpPending || isManualPortraitActive}
              onClick={() => void runPortraitAction('start', false)}
              title="从本地作品生成 2.4 秒高清无声动态肖像"
              className={`absolute inset-x-2 bottom-2 z-10 py-1 rounded-full bg-black/65 backdrop-blur-md border border-white/15 text-[10px] font-medium text-white/95 inline-flex items-center justify-center gap-1 whitespace-nowrap cursor-pointer hover:bg-black/85 transition-opacity disabled:opacity-80 ${hasStaticAvatar && !isPortraitActive ? 'md:opacity-0 group-hover/hero:opacity-100 focus:opacity-100' : ''}`}
            >
              {isPortraitOpPending || isPortraitActive ? <RefreshCw className="w-3 h-3 shrink-0 animate-spin motion-reduce:animate-none text-[var(--accent)]" /> : <Sparkles className="w-3 h-3 shrink-0 text-[var(--accent)]" />}
              {isPortraitOpPending ? '提交中…' : portraitTaskState === 'pending' ? '排队中…' : portraitTaskState === 'running' ? '生成中…' : '动态肖像'}
            </button>
          ) : null}
        </div>

        <div className="w-full flex-1 min-w-0 space-y-2.5">
          {safeReturnTo && safeReturnLabel ? (
            <div>
              <GlassCapsule size="sm" onClick={() => navigate(safeReturnTo)}>
                <ChevronLeft className="w-3.5 h-3.5" />
                <span className="max-w-[14rem] truncate">{bossMode ? '返回上一页' : safeReturnLabel}</span>
              </GlassCapsule>
            </div>
          ) : null}
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl md:text-3xl font-bold text-white">{actor?.name}</h1>
            {actor?.aliases && actor.aliases.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5 text-xs text-[var(--text-dim)]">
                <span>{(aliasesExpanded ? actor.aliases : actor.aliases.slice(0, 3)).join(' / ')}</span>
                {actor.aliases.length > 3 ? (
                  <button
                    type="button"
                    onClick={() => setAliasesExpanded((v) => !v)}
                    className="text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    {aliasesExpanded ? '收起' : `+${actor.aliases.length - 3}`}
                  </button>
                ) : null}
              </div>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-3 text-xs text-[var(--text-dim)]">
            {actor?.count != null || worksTotal !== null ? <span>库内 {actor?.count ?? worksTotal} 部</span> : null}
            {actor?.birthday ? <span>生日 {actor.birthday}</span> : null}
            {actor.birthplace && <span>出生地 {actor.birthplace}</span>}
            {actor?.height ? <span>身高 {actor.height} cm</span> : null}
            {measurements ? <span>三围 {measurements}</span> : null}
            {actor?.cup ? <span className="text-[var(--ink)]">罩杯 {actor.cup}</span> : null}
            {/* 1–5 星评分（再次点击当前星级清零） */}
            {(() => {
              const curStars = Number((actor as ActorDetail & { myRating?: number }).myRating || 0);
              return (
                <span className="inline-flex items-center gap-0.5 pl-1" title="点击为演员打分（再次点当前星级清除）">
                  {[1, 2, 3, 4, 5].map((st) => (
                    <button
                      key={st}
                      type="button"
                      onClick={async () => {
                        const next = curStars === st ? 0 : st;
                        try {
                          await setActorRating(actorId, next);
                          pushToast(next > 0 ? `已为 ${actor.name} 打出 ${next} 星` : '已清除演员评分', 'accent');
                          void qc.invalidateQueries({ queryKey: ['actor', actorId] });
                          void qc.invalidateQueries({ queryKey: ['actors'] });
                        } catch {
                          pushToast('保存评分失败', 'danger');
                        }
                      }}
                      className="p-0.5 cursor-pointer hover:scale-110 transition-transform"
                    >
                      <Star className={`w-3.5 h-3.5 ${st <= curStars ? 'fill-[var(--gold)] text-[var(--gold)]' : 'text-white/30'}`} />
                    </button>
                  ))}
                </span>
              );
            })()}
          </div>

          {actor.tagline && <p className="font-medium text-[var(--ink)]">{actor.tagline}</p>}
          {overview && <ActorOverview key={actorId} text={overview} />}

          {/* 动作按钮 + 官方 SNS */}
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <GlassCapsule
              size="sm"
              active={Boolean(actor?.favorite)}
              onClick={async () => {
                try {
                  await toggleActorFavorite(actorId, !actor.favorite);
                } catch {
                  pushToast('收藏更新失败，请稍后重试', 'danger');
                  return;
                }
                pushToast('演员收藏状态已更新', 'accent');
                void qc.invalidateQueries({ queryKey: ['actor', actorId] });
                void qc.invalidateQueries({ queryKey: ['actors'] });
              }}
            >
              <Heart className={`w-3.5 h-3.5 ${actor?.favorite ? 'fill-current' : ''}`} />
              {actor?.favorite ? '已收藏演员' : '收藏演员'}
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              active={Boolean(actor?.radar_followed)}
              onClick={async () => {
                const nextFollow = !actor?.radar_followed;
                try {
                  await toggleRadarFollow(actorId, nextFollow);
                  pushToast(
                    nextFollow ? `已加入发售雷达追更：${actor?.name}` : `已取消雷达追更：${actor?.name}`,
                    'accent',
                  );
                  void qc.invalidateQueries({ queryKey: ['actor', actorId] });
                  void qc.invalidateQueries({ queryKey: ['radar'] });
                } catch (e) {
                  pushToast(e instanceof Error ? e.message : '雷达追更更新失败', 'danger');
                }
              }}
            >
              <Radar className="w-3.5 h-3.5 text-[var(--ink)]" />
              {actor?.radar_followed ? '已雷达追更' : '雷达追更'}
            </GlassCapsule>
            {(() => {
              const rp = (actor as ActorDetail & { radar_progress?: { owned_count: number; missing_count: number; total_count: number } }).radar_progress;
              if (!actor?.radar_followed || !rp || rp.total_count <= 0) return null;
              return (
                <GlassCapsule size="sm" onClick={() => navigate(`/radar?actor_id=${actorId}`)}>
                  正片已收 {rp.owned_count}/{rp.total_count}
                  {rp.missing_count > 0 ? ` · 缺 ${rp.missing_count} 部` : ' · 已收齐'}
                </GlassCapsule>
              );
            })()}
            {canBatchPool && (
              <GlassCapsule
                size="sm"
                active={actorPendingPoolCount > 0}
                onClick={() => setPoolBatchOpen(true)}
                title="查看该演员订阅池里的待下载作品，支持一键筛选破解版并批量入库下载"
              >
                <Download className="w-3.5 h-3.5 text-[var(--ink)]" />
                订阅待下载{actorPendingPoolCount > 0 ? ` · ${actorPendingPoolCount}` : ''}
              </GlassCapsule>
            )}
            {canBatchLocalCopy && (
              <GlassCapsule
                size="sm"
                onClick={() => setLocalCopyOpen(true)}
                title="将该演员已入库网盘的破解或其他片源一键转存到本地片库"
              >
                <HardDrive className="w-3.5 h-3.5 text-[var(--ink)]" />
                网盘转存本地
              </GlassCapsule>
            )}
            {actorPluginActions.map((pa) => {
              const actionKey = `${pa.pluginId}:${pa.actionId}`;
              const isRunning = pa.mode === 'single' && pendingPluginKey === actionKey;
              return (
                <GlassCapsule
                  key={actionKey}
                  size="sm"
                  disabled={pa.mode === 'single' && Boolean(pendingPluginKey)}
                  onClick={() => {
                    if (pa.mode === 'batch') {
                      setActivePluginAction(pa);
                    } else {
                      void runSinglePluginAction(pa);
                    }
                  }}
                >
                  {isRunning ? (
                    <RefreshCw className="w-3.5 h-3.5 animate-spin motion-reduce:animate-none text-[var(--ink)]" />
                  ) : (
                    <Puzzle className="w-3.5 h-3.5 text-[var(--ink)]" />
                  )}
                  {pa.label}
                </GlassCapsule>
              );
            })}
            <ActorSocials key={actorId} id={actorId} links={sns.length ? sns : actor.sns || []} />
            {snsError && <GlassCapsule size="sm" onClick={() => void reloadSns()}>官号加载失败，重试</GlassCapsule>}
          </div>

          {pluginActionReceipt?.scopeKey === portraitScopeKey ? (
            <div
              role={pluginActionReceipt.ok ? 'status' : 'alert'}
              aria-live="polite"
              className="rounded-2xl border border-[var(--stroke)] bg-white/[0.04] px-3 py-2 flex items-center justify-between gap-2 text-xs"
            >
              <div className="flex items-start gap-2 min-w-0 flex-1">
                <Puzzle className="w-3.5 h-3.5 mt-0.5 shrink-0 text-[var(--ink)]" />
                <p className={`min-w-0 flex-1 break-words leading-relaxed ${pluginActionReceipt.ok ? 'text-white/90' : 'text-[var(--text-dim)]'}`}>
                  <span className="font-medium text-white/80">{pluginActionReceipt.label}</span>
                  {pluginActionReceipt.ok ? '：' : '（未完成）：'}
                  <span>{pluginActionReceipt.text}</span>
                </p>
              </div>
              <button
                type="button"
                onClick={() => setPluginActionReceipt(null)}
                className="shrink-0 text-[11px] text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                关闭
              </button>
            </div>
          ) : null}

          {showPortraitStatus ? (
            <div
              role="status"
              aria-live="polite"
              className="rounded-2xl border border-[var(--stroke)] bg-white/[0.04] px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs"
            >
              <div className="flex items-start gap-2 min-w-0 flex-1">
                {isPortraitActive ? (
                  <RefreshCw className="w-3.5 h-3.5 mt-0.5 shrink-0 animate-spin motion-reduce:animate-none text-[var(--accent)]" />
                ) : portraitTaskState === 'paused' ? (
                  <Pause className="w-3.5 h-3.5 mt-0.5 shrink-0 text-[var(--ink)]" />
                ) : portraitTaskState === 'ready' ? (
                  <Sparkles className="w-3.5 h-3.5 mt-0.5 shrink-0 text-[var(--accent)]" />
                ) : (
                  <span aria-hidden="true" className="w-1.5 h-1.5 mt-1.5 rounded-full shrink-0 bg-[var(--ink)]" />
                )}
                <div className="min-w-0 flex-1 space-y-0.5">
                  {portraitTaskMessage ? (
                    <p className="text-white/90 break-words leading-relaxed">{portraitTaskMessage}</p>
                  ) : null}
                  {portraitErrorNote ? (
                    <p className="text-[var(--text-dim)] break-words leading-relaxed">{portraitErrorNote}</p>
                  ) : null}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                {portraitErrorNote ? (
                  <GlassCapsule
                    size="sm"
                    disabled={portraitTaskQuery.isFetching || isPortraitOpPending}
                    onClick={() => { setLocalPortraitError(null); void portraitTaskQuery.refetch(); }}
                  >
                    <RefreshCw className={`w-3 h-3 ${portraitTaskQuery.isFetching ? 'animate-spin motion-reduce:animate-none' : ''}`} />
                    刷新进度
                  </GlassCapsule>
                ) : null}
                {isPortraitActive ? (
                  <>
                    <GlassCapsule
                      size="sm"
                      disabled={isPortraitOpPending}
                      onClick={() => void runPortraitAction('pause')}
                    >
                      <Pause className="w-3 h-3" /> 暂停
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      disabled={isPortraitOpPending}
                      onClick={() => void runPortraitAction('stop')}
                    >
                      停止
                    </GlassCapsule>
                  </>
                ) : portraitTaskState === 'paused' ? (
                  <>
                    <GlassCapsule
                      size="sm"
                      disabled={isPortraitOpPending}
                      onClick={() => void runPortraitAction('resume')}
                    >
                      <Play className="w-3 h-3" /> {portraitTask?.auto ? '单独继续' : '继续'}
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      disabled={isPortraitOpPending}
                      onClick={() => void runPortraitAction('stop')}
                    >
                      停止
                    </GlassCapsule>
                  </>
                ) : canRetryPortraitTask ? (
                  <GlassCapsule
                    size="sm"
                    disabled={isPortraitOpPending}
                    onClick={() => void runPortraitAction('start', Boolean(livePortrait))}
                  >
                    <RefreshCw className={`w-3 h-3 ${isPortraitOpPending ? 'animate-spin motion-reduce:animate-none' : ''}`} />
                    重试
                  </GlassCapsule>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      </div>

      {showGallery && <ActorGallery key={actorId} id={actorId} name={actor.name} avatars={actor.avatars} activeLivePortrait={showLiveHero ? livePortrait : ''} />}

      {showGallery && wardrobeError && <GlassCapsule onClick={() => void reloadWardrobe()}>人设与视觉档案加载失败，点击重试</GlassCapsule>}
      {showGallery && availableWardrobeDims.length > 0 && (
        <section className="space-y-3">
          <SectionHeader
            title="人设与视觉档案"
            badge={`${visibleWardrobe.length} 种`}
            action={
              availableWardrobeDims.length > 1 ? (
                <div
                  role="tablist"
                  aria-label="视觉档案维度切换"
                  className="inline-flex flex-wrap items-center gap-1 p-1 rounded-2xl sm:rounded-full max-w-full glass-bar edge-light-subtle edge-light"
                >
                  {availableWardrobeDims.map((dim) => {
                    const active = activeWardrobeDim === dim.key;
                    const cnt = visibleWardrobeByDim[dim.key].length;
                    return (
                      <button
                        key={dim.key}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => {
                          setWardrobeDim(dim.key);
                          setOutfit('');
                        }}
                        className={`px-2.5 sm:px-3 py-1 rounded-full text-xs font-medium whitespace-nowrap transition-all duration-200 cursor-pointer ${
                          active
                            ? 'bg-[rgba(var(--accent-rgb),0.28)] text-white border border-[rgba(var(--ink-rgb),0.48)] shadow-[0_2px_12px_rgba(var(--accent-rgb),0.25)]'
                            : 'text-[var(--text-dim)] hover:text-white border border-transparent'
                        }`}
                      >
                        {dim.label}
                        <span className="ml-1 text-[10.5px] opacity-75 tabular-nums">{cnt}</span>
                      </button>
                    );
                  })}
                </div>
              ) : null
            }
          />
          <HorizontalScrollRail
            key={`wardrobe-grid-${activeWardrobeDim}`}
            ariaLabel="人设与视觉档案列表"
            trackClassName="flex gap-3 pb-2"
          >
            {visibleWardrobe.map(({ item: o, candidates }) => {
              const activeImgUrl = candidates.find((u) => !brokenWardrobeImgUrls[u]) || '';
              return (
                <button
                  key={`${activeWardrobeDim}-${o.name}`}
                  aria-haspopup="dialog"
                  onClick={() => setOutfit(o.name)}
                  className="w-[136px] sm:w-[148px] aspect-[3/4] rounded-2xl overflow-hidden border border-white/15 hover:border-[rgba(var(--ink-rgb),0.55)] relative group cursor-pointer shrink-0 shadow-lg bg-[#16131C] text-left transition-all duration-200"
                >
                  {activeImgUrl ? (
                    <img
                      key={activeImgUrl}
                      ref={(img) => {
                        if (img && img.complete && img.naturalWidth === 0) {
                          queueMicrotask(() => markWardrobeImgBroken(activeImgUrl));
                        }
                      }}
                      loading="lazy"
                      alt=""
                      src={activeImgUrl}
                      onLoad={(e) => {
                        if (e.currentTarget.naturalWidth === 0) markWardrobeImgBroken(activeImgUrl);
                      }}
                      onError={() => markWardrobeImgBroken(activeImgUrl)}
                      className="relative object-cover object-[50%_18%] size-full transition-transform duration-300 group-hover:scale-105"
                    />
                  ) : (
                    <div
                      aria-hidden="true"
                      className="size-full flex flex-col items-center justify-center gap-2 pb-12 bg-gradient-to-br from-[rgba(var(--accent-rgb),0.22)] via-[#1B1624] to-[rgba(var(--ink-rgb),0.12)]"
                    >
                      <div className="w-11 h-11 rounded-2xl bg-white/[0.06] border border-white/[0.12] flex items-center justify-center text-[var(--ink)] shadow-inner">
                        <Sparkles className="w-5 h-5" />
                      </div>
                    </div>
                  )}
                  <span className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-[#0B0B0F]/92 via-[#0B0B0F]/35 to-transparent px-3 pb-3 pt-12">
                    <strong className="block truncate text-white text-sm">{o.name}</strong>
                    <span className="block mt-0.5 text-xs font-semibold text-[var(--ink)] tabular-nums">
                      {o.film_count > 0 ? `${o.film_count} 部作品` : `${o.count} 张写真`}
                    </span>
                  </span>
                </button>
              );
            })}
          </HorizontalScrollRail>
          {selected && (
            <OutfitAlbum
              key={`${actorId}-${activeWardrobeDim}-${selected.name}`}
              actor={actor}
              outfit={selected}
              dimension={activeWardrobeDim}
              media={media}
              onClose={() => {
                setOutfit('');
                if (searchParams.has('wardrobe') || searchParams.has('wdim')) {
                  const next = new URLSearchParams(searchParams);
                  next.delete('wardrobe');
                  next.delete('wdim');
                  setSearchParams(next, { replace: true });
                }
              }}
            />
          )}
        </section>
      )}

      {actorPlotTags.length > 0 ? (
        <section className="space-y-2.5">
          <SectionHeader title="常演剧情桥段" badge={`${actorPlotTags.length} 个`} />
          <div className="flex flex-wrap gap-2">
            {actorPlotTags.map((pt) => (
              <button
                key={pt.tag}
                type="button"
                onClick={() => {
                  const sp = new URLSearchParams({
                    tab: 'plot',
                    tag: String(pt.id),
                    tagName: pt.tag || pt.name,
                    actor: actor.name,
                  });
                  navigate(`/discover?${sp.toString()}`);
                }}
                className="group inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/[0.04] hover:bg-[rgba(var(--accent-rgb),0.18)] border border-white/[0.1] hover:border-[rgba(var(--ink-rgb),0.45)] text-xs text-white/90 transition-all cursor-pointer"
              >
                <Sparkles className="w-3 h-3 text-[var(--gold)] shrink-0" />
                <span className="font-medium">{pt.name}</span>
                <span className="text-[11px] text-[var(--ink)] tabular-nums">{pt.count} 部</span>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      {/* 2.5 生涯出品年份与年龄曲线 */}
      {careerBars.length >= 2 ? (
        <section className="glass-card p-5 space-y-3">
          <SectionHeader
            title="生涯出品曲线"
            badge={`${careerBars[0].year} – ${careerBars[careerBars.length - 1].year}`}
            subtitle="按发行年份统计库内作品密度（含当年出演年龄标注）"
          />
          <HorizontalScrollRail
            ariaLabel="生涯出品曲线"
            trackClassName="flex items-end gap-2.5 pb-1 h-32 pt-3"
          >
            {careerBars.map((b) => (
              <button
                key={b.year}
                type="button"
                onClick={() =>
                  navigate(
                    `/library?facetKind=actor&facetName=${encodeURIComponent(actor?.name || '')}&yearFrom=${b.year}&yearTo=${b.year}`,
                    {
                      state: { returnTo: `/actors/${actorId}`, returnLabel: `返回 ${actor?.name || '演员详情'}` },
                    },
                  )
                }
                title={`${b.year} 年${b.age ? `（${b.age} 岁）` : ''} · ${b.count} 部作品`}
                className="flex flex-col items-center gap-1 h-full justify-end min-w-[38px] shrink-0 group cursor-pointer"
              >
                <span className="text-[10px] text-[var(--ink)] tabular-nums">{b.count}</span>
                <div
                  className="w-6 rounded-t-lg transition-all group-hover:brightness-125"
                  style={{
                    height: `${b.pct}%`,
                    background: 'linear-gradient(180deg, var(--accent-2), var(--accent))',
                  }}
                />
                <span className="text-[10px] text-[var(--text-dim)] tabular-nums">{b.year}</span>
                {b.age ? <span className="text-[9px] text-[var(--text-faint)] tabular-nums">{b.age}岁</span> : null}
              </button>
            ))}
          </HorizontalScrollRail>
        </section>
      ) : null}

      {/* 2.8 演员剧照换批墙（纯沉浸式剧照墙，点击直达对应影片详情页） */}
      {actorStills.length > 0 ? (
        <section>
          <SectionHeader
            title="剧照"
            badge={`${visibleStills.length} 张`}
            action={
              <div className="flex items-center gap-1.5">
                {hasLiveStillCandidate && !prefersReducedMotion ? (
                  <GlassCapsule
                    size="sm"
                    active={liveMotion}
                    onClick={() => saveLiveMotion(!liveMotion)}
                    title={liveMotion ? '暂停剧照中的作品动态预览' : '开启少量作品动态预览'}
                  >
                    {liveMotion ? <Pause className="w-3 h-3" /> : <Play className="w-3 h-3" />}
                    {liveMotion ? '动态预览' : '仅静态'}
                  </GlassCapsule>
                ) : null}
                <GlassCapsule size="sm" onClick={() => setStillsSeed((s) => s + 1)}>
                  <RefreshCw className={`w-3.5 h-3.5 ${stillsLoading ? 'animate-spin' : ''}`} /> 换一批
                </GlassCapsule>
              </div>
            }
          />
          {visibleStills.length > 0 ? (
            <div ref={setWall} className="columns-2 sm:columns-3 md:columns-4 gap-3 space-y-3">
              {visibleStills.map((st, idx) => (
                <ActorStillTile
                  key={st.stillUrl}
                  stillUrl={st.stillUrl}
                  liveUrl={allowStillMotion && !lightbox && liveStillIndices.has(idx) ? st.liveUrl : undefined}
                  ratio={st.ratio}
                  index={idx}
                  title={st.mid > 0 ? '点击前往对应影片详情' : undefined}
                  onClick={() => {
                    if (st.mid > 0) {
                      navigate(`/item/${st.mid}`);
                    } else {
                      openLightbox([{ url: st.rawUrl, title: actor.name }]);
                    }
                  }}
                  onStillBroken={markStillBroken}
                  onLiveBroken={markLiveBroken}
                />
              ))}
            </div>
          ) : (
            <div className="glass-card px-5 py-8 flex flex-col items-center justify-center gap-3 text-center">
              <ImageIcon className="w-6 h-6 text-[var(--text-faint)]" />
              <p className="text-xs text-[var(--text-dim)]">这一批剧照暂不可用，可换一批继续浏览</p>
              <GlassCapsule size="sm" onClick={() => setStillsSeed((s) => s + 1)}>
                <RefreshCw className={`w-3.5 h-3.5 ${stillsLoading ? 'animate-spin' : ''}`} /> 换一批
              </GlassCapsule>
            </div>
          )}
        </section>
      ) : null}

      {/* 参演系列横轨 */}
      {actorSeries.length > 0 ? (
        <section>
          <SectionHeader title="参演系列" badge={`${actorSeries.length} 个`} />
          <HorizontalScrollRail ariaLabel="参演系列列表" trackClassName="flex gap-3 pb-2">
            {actorSeries.map((sr) => (
              <button
                key={sr.id || sr.name}
                type="button"
                onClick={() => navigate(`/library?facetKind=series&facetName=${encodeURIComponent(sr.name)}`, {
                  state: { returnTo: `/actors/${actorId}`, returnLabel: `返回 ${actor?.name || '演员详情'}` },
                })}
                className="w-44 shrink-0 glass-card overflow-hidden text-left cursor-pointer group"
              >
                <div className="aspect-video bg-black/40 overflow-hidden relative">
                  {sr.poster ? (
                    <>
                      <img
                        key={sr.poster}
                        src={transport.resolveMediaUrl(sr.poster)}
                        alt={sr.name}
                        loading="lazy"
                        className="w-full h-full object-cover object-[50%_20%] group-hover:scale-105 transition-transform duration-500"
                        onError={(e) => { e.currentTarget.style.display = 'none'; if (e.currentTarget.nextElementSibling instanceof HTMLElement) e.currentTarget.nextElementSibling.style.display = 'flex'; }}
                        onLoad={(e) => { e.currentTarget.style.display = ''; if (e.currentTarget.nextElementSibling instanceof HTMLElement) e.currentTarget.nextElementSibling.style.display = 'none'; }}
                      />
                      <div key={`fallback-${sr.poster}`} style={{ display: 'none' }} className="w-full h-full flex items-center justify-center text-[var(--text-faint)]">
                        <Layers className="w-5 h-5" />
                      </div>
                    </>
                  ) : (
                    <div className="w-full h-full flex items-center justify-center text-[var(--text-faint)]">
                      <Layers className="w-5 h-5" />
                    </div>
                  )}
                  <span className="absolute bottom-1.5 right-1.5 px-1.5 py-0.5 rounded bg-black/70 text-[10px] text-[var(--ink)] tabular-nums">
                    {sr.count} 部
                  </span>
                </div>
                <div className="px-2.5 py-2 text-xs font-medium text-white truncate group-hover:text-[var(--ink)]">
                  {sr.name}
                </div>
              </button>
            ))}
          </HorizontalScrollRail>
        </section>
      ) : null}

      <section id="actor-works-section" className="scroll-mt-24 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex items-center gap-2.5">
            <h2 className="font-bold text-lg text-white">参演作品</h2>
            {worksTotal !== null || worksLoadingInitial ? (
              <span className="px-2.5 py-0.5 rounded-full text-xs font-medium bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                {worksTotal !== null ? `${worksTotal} 部` : '加载中…'}
              </span>
            ) : null}
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-xs min-w-0 max-w-full">
            <div className="relative min-w-0 max-w-full">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={workQ}
                onChange={(e) => setWorkQ(e.target.value)}
                placeholder="在作品中搜索…"
                className="pl-7 pr-2.5 py-1 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white w-36 max-w-full"
              />
            </div>
            {(['中字', '破解', 'LTX', '4K'] as const).map((mk) => (
              <GlassCapsule key={mk} size="sm" active={workMark === mk} onClick={() => setWorkMark((v) => (v === mk ? '' : mk))}>
                {mk}
              </GlassCapsule>
            ))}
            <select
              aria-label="作品排序"
              value={workSort}
              onChange={(e) => setWorkSort(e.target.value)}
              className="px-2.5 py-1 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white cursor-pointer"
            >
              <option value="release" className="bg-[var(--bg-raised)]">按发售日</option>
              <option value="score" className="bg-[var(--bg-raised)]">按评分</option>
              <option value="myrating" className="bg-[var(--bg-raised)]">按我的评分</option>
              <option value="number" className="bg-[var(--bg-raised)]">按番号</option>
            </select>
            <GlassCapsule
              size="sm"
              onClick={() => {
                const sp = new URLSearchParams();
                const ids = [actorId];
                if (workCoActor && workCoActor.id > 0 && workCoActor.id !== actorId) {
                  ids.push(workCoActor.id);
                }
                sp.set('actor_id', ids.join(','));
                if (workQ.trim()) sp.set('q', workQ.trim());
                if (workMark) sp.set('marks', workMark);
                navigate(`/advanced-filter?${sp.toString()}`);
              }}
            >
              高级筛选 →
            </GlassCapsule>
          </div>
        </div>
        {workCoActor ? (
          <div className="flex items-center gap-2 text-xs">
            <span className="px-2.5 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)]">
              仅看与「{workCoActor.name}」共演作品
            </span>
            <button type="button" onClick={() => setWorkCoActor(null)} className="text-[var(--text-dim)] hover:text-white cursor-pointer">
              清除
            </button>
          </div>
        ) : null}
        {worksLoadingInitial ? (
          <div
            aria-busy="true"
            aria-label="正在加载参演作品"
            className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4"
          >
            {Array.from({ length: 6 }, (_, i) => (
              <div key={i} className="space-y-2">
                <SkeletonBlock className="aspect-[2/3] rounded-2xl" />
                <SkeletonBlock className="h-3.5 w-4/5" />
              </div>
            ))}
          </div>
        ) : worksError && !hasWorksResponse ? (
          <div className="glass-card px-5 py-8 flex flex-col items-center justify-center gap-3 text-center">
            <p className="text-xs text-[var(--text-dim)]">参演作品暂未加载成功，请检查连接后重试</p>
            <GlassCapsule size="sm" onClick={() => void refetchWorks()}>
              <RefreshCw className="w-3.5 h-3.5" /> 重新加载
            </GlassCapsule>
          </div>
        ) : media.length > 0 ? (
          <>
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
              {media.map((item) => (
                <PosterCard key={item.id} item={item} list={media} />
              ))}
            </div>
            {worksError ? (
              <div className="flex justify-center pt-1">
                <GlassCapsule size="sm" onClick={() => void refetchWorks()}>
                  <RefreshCw className="w-3.5 h-3.5" /> 作品列表更新失败，点击重试
                </GlassCapsule>
              </div>
            ) : null}
            {hasMoreWorks ? (
              <div className="flex justify-center pt-2">
                <GlassCapsule onClick={() => void fetchMoreWorks()} disabled={loadingMoreWorks}>
                  {loadingMoreWorks ? '加载中…' : `加载更多作品 (${media.length} / ${worksTotal ?? media.length})`}
                </GlassCapsule>
              </div>
            ) : null}
          </>
        ) : (
          <div className="glass-card px-5 py-8 flex flex-col items-center justify-center gap-3 text-center">
            <p className="text-xs text-[var(--text-dim)]">
              {hasActiveWorkFilter ? '当前筛选条件下暂无匹配作品' : '库内暂无该演员的参演作品'}
            </p>
            {hasActiveWorkFilter ? (
              <GlassCapsule
                size="sm"
                onClick={() => {
                  setWorkQ('');
                  setWorkMark('');
                  setWorkCoActor(null);
                }}
              >
                重置筛选
              </GlassCapsule>
            ) : null}
          </div>
        )}
      </section>

      {/* 4. 常合作共演（点击合作次数自动定位回上方参演作品区） */}
      {coActors.length > 0 ? (
        <section>
          <SectionHeader title="常合作共演" subtitle="点击姓名进档案，点合作次数直接筛选并定位共演作品" />
          <div className="flex flex-wrap gap-3">
            {coActors.map((ca) => {
              const coCandidates = [ca.avatar, ca.image]
                .map((u) => (u?.trim() ? transport.resolveMediaUrl(u.trim()) : ''))
                .filter((u, idx, arr) => Boolean(u) && arr.indexOf(u) === idx);
              const coImgUrl = coCandidates.find((u) => !brokenCoActorUrls[u]) || '';
              return (
              <div
                key={ca.id}
                className="glass-card px-3.5 py-2 flex items-center gap-2.5"
              >
                <button
                  type="button"
                  data-actor-id={ca.id}
                  onClick={() => navigate(`/actors/${ca.id}`)}
                  className="flex items-center gap-2.5 cursor-pointer text-left"
                >
                  <span className="relative w-9 h-9 rounded-full overflow-hidden bg-[var(--soft)] grid place-items-center text-sm shrink-0">
                    {ca.name.slice(0, 1)}
                    {coImgUrl ? (
                      <img
                        key={coImgUrl}
                        ref={(img) => {
                          if (img && img.complete && img.naturalWidth === 0) {
                            queueMicrotask(() => markCoActorUrlBroken(coImgUrl));
                          }
                        }}
                        src={coImgUrl}
                        alt=""
                        loading="lazy"
                        className="absolute inset-0 w-full h-full object-cover object-top"
                        onLoad={(e) => {
                          if (e.currentTarget.naturalWidth === 0) markCoActorUrlBroken(coImgUrl);
                        }}
                        onError={() => markCoActorUrlBroken(coImgUrl)}
                      />
                    ) : null}
                  </span>
                  <span className="text-xs font-medium text-white hover:text-[var(--ink)]">{ca.name}</span>
                </button>
                {ca.count != null ? (
                  <button
                    type="button"
                    title={`查看与 ${ca.name} 的全部共演作品`}
                    onClick={() => {
                      setWorkCoActor({ id: ca.id, name: ca.name });
                      document.getElementById('actor-works-section')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
                    }}
                    className="px-2 py-0.5 rounded-full bg-white/[0.06] hover:bg-[var(--soft)] text-[10px] text-[var(--text-dim)] hover:text-[var(--ink)] cursor-pointer tabular-nums"
                  >
                    合作 {ca.count} 次
                  </button>
                ) : null}
              </div>
              );
            })}
          </div>
        </section>
      ) : null}

      {poolBatchOpen && (
        <ActorPoolBatchModal
          actorId={actorId}
          actorName={actor.name}
          onClose={() => setPoolBatchOpen(false)}
          onCompleted={() => {
            void qc.invalidateQueries({ queryKey: ['actor', actorId] });
            void qc.invalidateQueries({ queryKey: ['actor-media', actorId] });
            void qc.invalidateQueries({ queryKey: ['actor-pool-pending', actorId] });
            void qc.invalidateQueries({ queryKey: ['actor-pool-pending-count', actorId] });
            void qc.invalidateQueries({ queryKey: ['pool'] });
          }}
        />
      )}

      {localCopyOpen && (
        <ActorLocalCopyModal
          actorId={actorId}
          actorName={actor.name}
          onClose={() => setLocalCopyOpen(false)}
          onCompleted={() => {
            void qc.invalidateQueries({ queryKey: ['actor', actorId] });
            void qc.invalidateQueries({ queryKey: ['actor-media', actorId] });
            void qc.invalidateQueries({ queryKey: ['local-copies'] });
          }}
        />
      )}

      {activePluginAction && (
        <ActorPluginBatchModal
          pluginId={activePluginAction.pluginId}
          actionId={activePluginAction.actionId}
          title={activePluginAction.label}
          actorId={actorId}
          actorName={actor.name}
          onClose={() => setActivePluginAction(null)}
          onCompleted={() => {
            void qc.invalidateQueries({ queryKey: ['actor', actorId] });
            void qc.invalidateQueries({ queryKey: ['actor-media', actorId] });
          }}
        />
      )}
    </div>
  );
};
