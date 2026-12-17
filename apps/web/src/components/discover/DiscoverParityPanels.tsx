import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  BookOpen,
  Layers as TonightIcon,
  Flame,
  FolderPlus,
  Hash,
  Heart,
  Play,
  Plus,
  Search,
  SkipForward,
  Sparkles,
  Trash2,
  Users,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  fetchActors,
  fetchBrowse,
  fetchClientConfig,
  toggleActorFavorite,
  toggleFavorite,
} from '@/api/client';
import {
  createVirtualFacet,
  deleteVirtualFacet,
  fetchAnalyzedFilmsV1,
  fetchSeriesByTags,
  fetchTopFacetSuggestions,
  fetchVirtualFacets,
  fetchTopFacetSuggestionsPage,
} from '@/api/averaV1';
import { MarkBadges } from '@/components/media/MarkBadges';
import { channelLabel, ContentChannels } from '@/components/media/ContentChannels';
import { useTonight } from '@/components/Tonight';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

const LETTERS = ['ALL', ...'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split(''), '#'];

/* =========================================================================
 * 1. 番号前缀字母字典（继承旧仓 PrefixPage）
 * ========================================================================= */
export const PrefixDictPanel: React.FC = () => {
  const navigate = useNavigate();
  const [letter, setLetter] = useState('ALL');
  const [prefixQ, setPrefixQ] = useState('');
  const { authUser } = useApp();
  const { data: prefixGroups = [], isLoading, isError, refetch } = useQuery({
    queryKey: ['prefix-dict', authUser?.id ?? authUser?.user_id],
    queryFn: async ({ signal }) => {
      const groups = new Map<string, { prefix: string; count: number }>();
      for (let offset = 0; !signal.aborted;) {
        const page = await fetchTopFacetSuggestionsPage('prefix', '', 200, offset);
        for (const item of page.items) groups.set(item.name, { prefix: item.name, count: item.count });
        offset += page.items.length;
        if (!page.has_more || !page.items.length) break;
      }
      return [...groups.values()];
    },
  });
  const filtered = prefixGroups.filter((g) => {
    if (prefixQ.trim() && !g.prefix.includes(prefixQ.trim().toUpperCase())) return false;
    if (letter === 'ALL') return true;
    if (letter === '#') return !/^[A-Z]/.test(g.prefix);
    return g.prefix.startsWith(letter);
  });

  return (
    <div className="space-y-4">
      <SectionHeader
        title="番号前缀与厂牌字母字典"
        badge={`${prefixGroups.length} 个前缀`}
        subtitle="按字母或直接输入前缀定位厂牌系列，支持直达全库筛选"
        action={
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (prefixQ.trim()) navigate(`/library?prefix=${encodeURIComponent(prefixQ.trim().toUpperCase())}`);
            }}
            className="flex items-center gap-1.5"
          >
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={prefixQ}
                onChange={(e) => setPrefixQ(e.target.value)}
                placeholder="搜或直达前缀（如 SSIS）"
                className="pl-8 pr-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white w-48"
              />
            </div>
            {prefixQ.trim() ? (
              <GlassCapsule size="sm" type="submit">
                直达全库
              </GlassCapsule>
            ) : null}
          </form>
        }
      />
      <div className="flex flex-wrap gap-1">
        {LETTERS.map((ch) => (
          <button
            key={ch}
            type="button"
            onClick={() => setLetter(ch)}
            className={[
              'px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer transition-colors',
              letter === ch
                ? 'bg-[var(--accent)] text-[var(--on-accent)]'
                : 'bg-white/[0.05] text-[var(--text-dim)] hover:text-white hover:bg-white/[0.12]',
            ].join(' ')}
          >
            {ch}
          </button>
        ))}
      </div>

      {isLoading ? '正在读取前缀…' : isError ? <GlassCapsule onClick={() => void refetch()}>读取失败，重试</GlassCapsule> : filtered.length === 0 ? (
        <EmptyGlassState icon={<Hash className="w-6 h-6" />} title="该字母下暂无番号前缀" />
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 gap-3">
          {filtered.map((g) => (
            <button
              key={g.prefix}
              type="button"
              onClick={() => navigate(`/library?prefix=${encodeURIComponent(g.prefix)}&prefix_exact=1`)}
              className="glass-card p-3.5 text-left hover:border-[var(--ink)] cursor-pointer flex items-center justify-between gap-2"
            >
              <span className="text-sm font-bold text-white font-mono">{g.prefix}</span>
              <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                {g.count}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

/* =========================================================================
 * 2. 按标签找系列（继承旧仓 SeriesByTagPage）
 * ========================================================================= */
export const SeriesByTagsPanel: React.FC = () => {
  const navigate = useNavigate();
  const [pickedTags, setPickedTags] = useState<string[]>([]);
  const { data: topTags = [] } = useQuery({
    queryKey: ['v1-top-tags-sbt'],
    queryFn: () => fetchTopFacetSuggestions('tag', '', 24),
  });
  const { data: series = [], isFetching } = useQuery({
    queryKey: ['v1-series-by-tags', pickedTags],
    queryFn: () => fetchSeriesByTags(pickedTags),
    enabled: pickedTags.length > 0 && !transport.isDemoMode(),
  });

  const toggle = (name: string) =>
    setPickedTags((p) => (p.includes(name) ? p.filter((x) => x !== name) : [...p, name]));

  return (
    <div className="space-y-4">
      <SectionHeader
        title="按标签交叉找系列"
        subtitle="勾选 1–3 个感兴趣标签，自动发现高频命中的系列合集"
      />
      <div className="flex flex-wrap gap-1.5">
        {topTags.map((t) => (
          <GlassCapsule key={t.name} size="sm" active={pickedTags.includes(t.name)} onClick={() => toggle(t.name)}>
            {t.name} ({t.count})
          </GlassCapsule>
        ))}
      </div>

      {pickedTags.length === 0 ? (
        <EmptyGlassState icon={<Sparkles className="w-6 h-6" />} title="请先点选上方标签" desc="支持多标签交集发现宝藏系列" />
      ) : isFetching ? (
        <div className="text-xs text-[var(--text-dim)] py-8 text-center">正在匹配系列…</div>
      ) : series.length === 0 ? (
        <EmptyGlassState title="未找到同时匹配这些标签的系列" />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3.5">
          {series.map((s, idx) => (
            <div
              key={String(s.name || idx)}
              onClick={() => navigate(`/library?facetKind=series&facetName=${encodeURIComponent(String(s.name || ''))}`)}
              className="glass-card p-4 flex items-center justify-between gap-3 cursor-pointer"
            >
              <div className="min-w-0">
                <div className="text-sm font-bold text-white truncate">{String(s.name || '')}</div>
                <div className="text-[11px] text-[var(--text-dim)]">匹配 {String(s.matched ?? s.count ?? 0)} 部</div>
              </div>
              <span className="text-xs text-[var(--ink)] shrink-0">查看 →</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

/* =========================================================================
 * 3. 划卡盲盒（支持键盘 ← 跳过 / ↑ 今晚候选 / → 收藏 / Enter 进详情 + 立体叠卡视觉）
 * ========================================================================= */
export const SwipeDiscoveryPanel: React.FC = () => {
  const tonight = useTonight();
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const [kind, setKind] = useState<'media' | 'actor'>('media');
  const [idx, setIdx] = useState(0);

  const { data: mediaRes } = useQuery({
    queryKey: ['swipe-media'],
    queryFn: () => fetchBrowse({ sort: 'random', limit: 40, onlineOnly: true }),
    enabled: kind === 'media',
  });
  const { data: actorRes } = useQuery({
    queryKey: ['swipe-actors'],
    queryFn: () => fetchActors({ sort: 'count', limit: 40 }),
    enabled: kind === 'actor',
  });

  const mediaList = mediaRes?.items ?? [];
  const actorList = actorRes?.items ?? [];
  const curMedia = mediaList[idx % Math.max(1, mediaList.length)];
  const nextMedia = mediaList[(idx + 1) % Math.max(1, mediaList.length)];
  const curActor = actorList[idx % Math.max(1, actorList.length)];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (tonight.drawerOpen) return;
      if (kind === 'media' && curMedia) {
        if (e.key === 'ArrowLeft') {
          e.preventDefault();
          setIdx((i) => i + 1);
        } else if (e.key === 'ArrowUp') {
          e.preventDefault();
          if (tonight.add(curMedia.id)) setIdx((i) => i + 1);
        } else if (e.key === 'ArrowRight') {
          e.preventDefault();
          void toggleFavorite(curMedia.id, true).then(() => {
            pushToast(`${curMedia.number} 已收藏 ♥`, 'accent');
            setIdx((i) => i + 1);
          });
        } else if (e.key === 'Enter') {
          e.preventDefault();
          navigate(`/item/${curMedia.id}`);
        }
      } else if (kind === 'actor' && curActor) {
        if (e.key === 'ArrowLeft') {
          e.preventDefault();
          setIdx((i) => i + 1);
        } else if (e.key === 'ArrowRight') {
          e.preventDefault();
          void toggleActorFavorite(curActor.id).then(() => {
            pushToast(`已收藏演员 ${curActor.name} ♥`, 'accent');
            setIdx((i) => i + 1);
          });
        } else if (e.key === 'Enter') {
          e.preventDefault();
          navigate(`/actors/${curActor.id}`);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [kind, curMedia, curActor, navigate, pushToast, tonight.add, tonight.drawerOpen]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1.5 p-1 rounded-full glass-bar edge-light-subtle edge-light">
          <GlassCapsule size="sm" active={kind === 'media'} onClick={() => { setKind('media'); setIdx(0); }}>
            <Flame className="w-3.5 h-3.5" /> 划卡选片
          </GlassCapsule>
          <GlassCapsule size="sm" active={kind === 'actor'} onClick={() => { setKind('actor'); setIdx(0); }}>
            <Users className="w-3.5 h-3.5" /> 划卡选演员
          </GlassCapsule>
        </div>
        <span className="text-[11px] text-[var(--text-faint)] font-mono hidden sm:inline">
          ← 跳过 · ↑ 今晚候选 · → 收藏 · Enter 详情
        </span>
      </div>

      {kind === 'media' && curMedia ? (
        <div className="relative max-w-xl mx-auto pt-3 pb-4">
          {/* 立体叠卡背影（下一部预告轮廓） */}
          {nextMedia && nextMedia.id !== curMedia.id ? (
            <div className="absolute inset-x-6 top-0 bottom-7 rounded-3xl overflow-hidden border border-white/10 bg-[#15121B] scale-[0.95] opacity-55 pointer-events-none">
              {(nextMedia.fanart || nextMedia.poster) ? (
                <img
                  src={transport.resolveMediaUrl(nextMedia.fanart || nextMedia.poster)}
                  alt=""
                  className="w-full h-full object-cover blur-[2px] opacity-40"
                />
              ) : null}
            </div>
          ) : null}

          <div className="relative glass-card edge-light p-5 space-y-4 shadow-[0_24px_60px_rgba(0,0,0,0.6)]">
            <div
              onClick={() => navigate(`/item/${curMedia.id}`)}
              className="relative aspect-[16/10] rounded-2xl overflow-hidden bg-black/50 cursor-pointer group"
            >
              {(curMedia.fanart || curMedia.poster) ? (
                <img
                  src={transport.resolveMediaUrl(curMedia.fanart || curMedia.poster)}
                  alt={curMedia.title}
                  className="w-full h-full object-cover group-hover:scale-[1.03] transition-transform duration-500"
                />
              ) : (
                <div className="w-full h-full flex items-center justify-center text-2xl font-bold text-white/25 font-mono">
                  {curMedia.number}
                </div>
              )}
              <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-transparent" />
              <div className="absolute top-3 left-3">
                <MarkBadges marks={curMedia.marks} hasChapters={curMedia.has_chapters} size="sm" />
              </div>
              <div className="absolute bottom-3 left-3.5 right-3.5 flex items-end justify-between gap-2">
                <span className="px-2.5 py-0.5 rounded-full bg-black/65 backdrop-blur-md text-xs font-bold text-[var(--ink)] tabular-nums border border-white/15">
                  {curMedia.number}
                </span>
                <span className="text-[11px] text-white/75">点击封面查看详情 →</span>
              </div>
            </div>

            <div className="space-y-1">
              <div className="text-base font-bold text-white line-clamp-2 leading-snug">{curMedia.title}</div>
              {(curMedia.actors?.length || curMedia.studio) ? (
                <div className="text-xs text-[var(--text-dim)] truncate">
                  {[...(curMedia.actors || []), curMedia.studio].filter(Boolean).join(' · ')}
                </div>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center justify-center gap-2.5 pt-1">
              <GlassCapsule size="md" onClick={() => setIdx((i) => i + 1)}>
                <SkipForward className="w-4 h-4" /> 跳过
              </GlassCapsule>
              {curMedia.source_count === 0 || curMedia.is_online === false ?
                <GlassCapsule size="md" onClick={() => navigate(`/item/${curMedia.id}?tab=files`)}>
                  {curMedia.source_count === 0 ? '仅有资料 · 查看详情' : '暂时离线 · 查看文件'}
                </GlassCapsule> : <GlassCapsule size="md" onClick={() => navigate(`/play/${curMedia.id}`)}>
                <Play className="w-4 h-4 fill-current text-[var(--ink)]" /> 立即播放
              </GlassCapsule>}
              <GlassCapsule
                size="md"
                disabled={!tonight.available}
                onClick={() => { if (tonight.add(curMedia.id)) setIdx((i) => i + 1); }}
              >
                <TonightIcon className="size-4" /> 今晚候选
              </GlassCapsule>
              <PrimaryCta
                size="md"
                onClick={async () => {
                  await toggleFavorite(curMedia.id, true);
                  pushToast(`${curMedia.number} 已收藏 ♥`, 'accent');
                  setIdx((i) => i + 1);
                }}
              >
                <Heart className="w-4 h-4 fill-current" /> 收藏
              </PrimaryCta>
            </div>
          </div>
        </div>
      ) : kind === 'actor' && curActor ? (
        <div className="max-w-sm mx-auto glass-card edge-light p-6 text-center space-y-4 shadow-[0_24px_60px_rgba(0,0,0,0.55)]">
          <div
            onClick={() => navigate(`/actors/${curActor.id}`)}
            className="w-44 h-44 mx-auto rounded-full overflow-hidden border-2 border-[var(--accent-2)] bg-black/40 cursor-pointer shadow-xl"
          >
            {curActor.image || curActor.avatar ? (
              <img src={transport.resolveMediaUrl(curActor.image || curActor.avatar)} alt={curActor.name} className="w-full h-full object-cover" />
            ) : (
              <div className="w-full h-full flex items-center justify-center text-3xl font-bold text-white/30">
                {curActor.name.slice(0, 1)}
              </div>
            )}
          </div>
          <div>
            <div className="text-lg font-bold text-white">{curActor.name}</div>
            <div className="text-xs text-[var(--text-dim)] mt-0.5">收录作品 {curActor.count ?? curActor.media_count ?? 0} 部</div>
          </div>
          <div className="flex items-center justify-center gap-3">
            <GlassCapsule size="md" onClick={() => setIdx((i) => i + 1)}>
              <SkipForward className="w-4 h-4" /> 下一位
            </GlassCapsule>
            <PrimaryCta
              size="md"
              onClick={async () => {
                await toggleActorFavorite(curActor.id);
                pushToast(`已收藏演员 ${curActor.name} ♥`, 'accent');
                setIdx((i) => i + 1);
              }}
            >
              <Heart className="w-4 h-4 fill-current" /> 收藏演员
            </PrimaryCta>
          </div>
        </div>
      ) : (
        <EmptyGlassState title={kind === 'media' ? '暂无在线片源' : '暂无演员资料'}
          desc={kind === 'media' ? '只有资料或暂时离线的作品仍可在片库查看。' : undefined}
          action={<GlassCapsule onClick={() => navigate(kind === 'media' ? '/library' : '/actors')}>去浏览</GlassCapsule>} />
      )}
    </div>
  );
};

/* =========================================================================
 * 4. 自建虚拟分类管理（继承旧仓 SelfFacetPage）
 * ========================================================================= */
export const VirtualFacetsPanel: React.FC = () => {
  const { pushToast, authUser } = useApp();
  const [saving, setSaving] = useState(false);
  const [kind, setKind] = useState<'tag' | 'series'>('tag');
  const [name, setName] = useState('');
  const { data: list = [], refetch, isError, isLoading } = useQuery({
    queryKey: ['v1-virtual-facets', authUser?.id ?? authUser?.user_id],
    queryFn: fetchVirtualFacets,
    enabled: !transport.isDemoMode(),
  });

  return (
    <div className="glass-card p-6 space-y-4">
      <SectionHeader
        title="自建分类"
        badge={`${list.length} 个`}
        subtitle="可自建标签和系列。厂牌来自影片资料，可在片库按厂牌浏览。"
      />
      <div className="flex flex-wrap gap-2 text-xs">
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value as typeof kind)}
          className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
        >
          <option value="tag" className="bg-[var(--bg-raised)]">自建标签</option>
          <option value="series" className="bg-[var(--bg-raised)]">自建系列</option>
        </select>
        <input
          maxLength={60} disabled={saving} value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="输入自建分类名称…"
          className="flex-1 min-w-[200px] px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
        />
        <PrimaryCta
          size="sm"
          disabled={saving || !name.trim()}
          onClick={async () => {
            if (list.some(v => v.kind === kind && v.name === name.trim())) {
              pushToast('已存在同名分类。', 'info');
              return;
            }
            setSaving(true);
            try {
              await createVirtualFacet(kind, name.trim());
              setName('');
              pushToast('分类已保存', 'accent');
              await refetch();
            } catch {
              pushToast('保存失败，请检查是否与片库分类重名，或稍后重试。', 'danger');
            } finally { setSaving(false); }
          }}
        >
          <Plus className="w-3.5 h-3.5" /> 新建分类
        </PrimaryCta>
      </div>
      {isLoading ? '正在读取…' : isError ? <GlassCapsule onClick={() => void refetch()}>分类读取失败，重试</GlassCapsule> : list.length === 0 ? (
        <EmptyGlassState icon={<FolderPlus className="w-6 h-6" />} title="暂未创建自定义虚拟分类" />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3">
          {list.map((vf, i) => (
            <div key={`${String(vf.kind)}-${String(vf.name)}-${i}`} className="px-4 py-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between text-xs">
              <div>
                <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] mr-2">
                  {vf.kind === 'tag' ? '标签' : vf.kind === 'series' ? '系列' : vf.kind === 'studio' ? '厂牌' : String(vf.kind)}
                </span>
                <span className="font-semibold text-white">{String(vf.name)}</span>
              </div>
              <button
                type="button"
                onClick={async () => {
                  if (!window.confirm(`删除自建分类「${String(vf.name)}」？不会删除影片文件。`)) return;
                  try {
                    await deleteVirtualFacet(String(vf.kind), String(vf.name));
                    pushToast('已删除分类', 'info');
                    await refetch();
                  } catch { pushToast('分类未能删除，请刷新后重试。', 'danger'); }
                }}
                className="p-1 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

/* =========================================================================
 * 5. 已用 AI 拆解的影片总览（对照鸿蒙 v3.0.1.0 AnalyzedFilmsPage）
 * ========================================================================= */
const ANALYZED_PAGE_SIZE = 48;
export const AnalyzedFilmsPanel: React.FC = () => {
  const navigate = useNavigate();
  const [q, setQ] = useState('');
  const [storyOnly, setStoryOnly] = useState(false);
  const [contentType, setContentType] = useState('');
  const [page, setPage] = useState(0);
  const { data: cfg } = useQuery({ queryKey: ['client-config'], queryFn: fetchClientConfig });

  const { data, isLoading, isError, refetch, isPlaceholderData } = useQuery({
    queryKey: ['v1-analyzed-films', q.trim(), storyOnly, contentType, page],
    queryFn: () => fetchAnalyzedFilmsV1({
      limit: ANALYZED_PAGE_SIZE, offset: page * ANALYZED_PAGE_SIZE, q, story_only: storyOnly, content_type: contentType,
    }),
    placeholderData: (previous) => previous,
    enabled: !transport.isDemoMode(),
  });

  const items = data?.items ?? [];
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / ANALYZED_PAGE_SIZE));
  const channels = Object.entries(data?.type_counts ?? {}).map(([key, count]) => ({
    key, count, label: channelLabel(key, cfg?.content_types),
  }));
  const paging = pages > 1 || page > 0 ? (
    <div className="flex justify-center items-center gap-3 text-xs tabular-nums text-[var(--text-dim)]">
      <GlassCapsule size="sm" disabled={!page || isPlaceholderData} className="disabled:opacity-40"
        onClick={() => setPage(page - 1)}>上一页</GlassCapsule>
      <span aria-live="polite">第 {page + 1} / {pages} 页</span>
      <GlassCapsule size="sm" disabled={page + 1 >= pages || isPlaceholderData} className="disabled:opacity-40"
        onClick={() => setPage(page + 1)}>下一页</GlassCapsule>
    </div>
  ) : null;

  return (
    <div className="space-y-4">
      <SectionHeader
        title="已用 AI 拆解的影片"
        badge={data ? `${data.total.toLocaleString()} 部` : undefined}
        subtitle="按番号、片名或剧情摘要搜索，点「视觉小说」阅读图文故事"
      />
      <ContentChannels channels={channels} value={contentType} total={contentType ? undefined : data?.total}
        onChange={(key) => { setContentType(key); setPage(0); }} />
      <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={q}
                onChange={(e) => { setQ(e.target.value); setPage(0); }}
                placeholder="搜番号、标题或剧情…"
                className="pl-8 pr-3 py-1.5 rounded-full bg-[var(--stroke)] border border-[var(--stroke)] text-xs w-48"
              />
            </div>
            <GlassCapsule size="sm" active={storyOnly} onClick={() => { setStoryOnly(!storyOnly); setPage(0); }}>
              <BookOpen className="w-3.5 h-3.5" /> 仅看已有轻小说
            </GlassCapsule>
        <div className="ml-auto">{paging}</div>
      </div>

      {isError ? (
        <EmptyGlassState title="已拆解影片暂时无法加载" desc="请检查连接和访问权限后重试。"
          action={<GlassCapsule onClick={() => void refetch()}>重新加载</GlassCapsule>} />
      ) : isLoading || isPlaceholderData ? (
        <div className="py-10 text-center text-xs text-[var(--text-dim)]">正在加载已拆解影片…</div>
      ) : items.length === 0 ? (
        <EmptyGlassState
          icon={<Sparkles className="w-6 h-6" />}
          title="暂无匹配的已拆解影片"
          desc={q || storyOnly || contentType ? '试试其他关键词，或放宽筛选条件。' : '在影片详情页点击「AI 拆解章节」，拆解完成后就能在这里看到。'}
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {items.map((it, idx) => {
            const mid = Number(it.metadata_id || it.item_id || it.id || 0);
            const poster = String(it.fanart || it.poster || it.thumb || '');
            return (
              <div
                key={String(it.canonical_key || mid || idx)}
                onClick={() => mid && navigate(`/item/${mid}`)}
                className="glass-card p-3.5 flex gap-3.5 cursor-pointer hover:border-[var(--ink)] transition-colors"
              >
                <div className="w-24 aspect-[116/164] rounded-xl overflow-hidden bg-black/50 shrink-0">
                  {poster ? <img src={transport.resolveMediaUrl(poster)} alt="" className="w-full h-full object-cover" /> : null}
                </div>
                <div className="min-w-0 flex-1 flex flex-col justify-between gap-2">
                  <div className="space-y-1">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-mono font-bold text-[var(--ink)]">{String(it.number || it.canonical_key || '')}</span>
                      <span className="text-[10px] text-[var(--text-faint)] tabular-nums">
                        {Number(it.chapter_count || 0)} 幕
                      </span>
                    </div>
                    <div className="text-xs font-semibold text-white line-clamp-2">{String(it.title || '')}</div>
                    {it.summary ? (
                      <p className="text-[11px] text-[var(--text-dim)] line-clamp-2 leading-relaxed">{String(it.summary)}</p>
                    ) : null}
                  </div>
                  <div className="flex items-center justify-end gap-1.5">
                    {mid > 0 ? (
                      <GlassCapsule
                        size="sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          navigate(`/story/${mid}`);
                        }}
                      >
                        <BookOpen className="w-3 h-3 text-[var(--ink)]" /> 视觉小说
                      </GlassCapsule>
                    ) : null}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
      {items.length > 6 && !isPlaceholderData ? paging : null}
    </div>
  );
};
