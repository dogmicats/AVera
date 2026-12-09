import React, { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Clock,
  Flame,
  FolderPlus,
  Hash,
  Heart,
  Plus,
  SkipForward,
  Sparkles,
  Trash2,
  Users,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  fetchActors,
  fetchBrowse,
  toggleActorFavorite,
  toggleFavorite,
  toggleWatchLater,
} from '@/api/client';
import {
  createVirtualFacet,
  deleteVirtualFacet,
  fetchSeriesByTags,
  fetchTopFacetSuggestions,
  fetchVirtualFacets,
} from '@/api/averaV1';
import { MarkBadges } from '@/components/media/MarkBadges';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

const LETTERS = ['ALL', ...'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split(''), '#'];

/* =========================================================================
 * 1. 番号前缀字母字典（继承旧仓 PrefixPage）
 * ========================================================================= */
export const PrefixDictPanel: React.FC = () => {
  const navigate = useNavigate();
  const [letter, setLetter] = useState('ALL');
  const { data: browse } = useQuery({
    queryKey: ['prefix-dict-source'],
    queryFn: () => fetchBrowse({ limit: 200, offset: 0, sort: 'recent' }),
  });

  const prefixGroups = useMemo(() => {
    const counts = new Map<string, { prefix: string; count: number; samplePoster?: string }>();
    for (const item of browse?.items || []) {
      const m = (item.number || '').toUpperCase().match(/^([A-Z]{2,8})[-_\s]?\d/);
      if (!m) continue;
      const pfx = m[1];
      const prev = counts.get(pfx);
      if (prev) {
        prev.count += 1;
      } else {
        counts.set(pfx, { prefix: pfx, count: 1, samplePoster: item.poster || item.fanart });
      }
    }
    return [...counts.values()].sort((a, b) => b.count - a.count || a.prefix.localeCompare(b.prefix));
  }, [browse]);

  const filtered = prefixGroups.filter((g) => {
    if (letter === 'ALL') return true;
    if (letter === '#') return !/^[A-Z]/.test(g.prefix);
    return g.prefix.startsWith(letter);
  });

  return (
    <div className="space-y-4">
      <SectionHeader
        title="番号前缀与厂牌字母字典"
        badge={`${prefixGroups.length} 个前缀`}
        subtitle="按字母快速定位厂牌番号系列，点击直达对应片库视图"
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

      {filtered.length === 0 ? (
        <EmptyGlassState icon={<Hash className="w-6 h-6" />} title="该字母下暂无番号前缀" />
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 gap-3">
          {filtered.map((g) => (
            <button
              key={g.prefix}
              type="button"
              onClick={() => navigate(`/library?q=${encodeURIComponent(`${g.prefix}-`)}`)}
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
 * 3. 划卡选片 & 划卡选演员（继承旧仓 MediaSwipePage & ActorSwipePage）
 * ========================================================================= */
export const SwipeDiscoveryPanel: React.FC = () => {
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const [kind, setKind] = useState<'media' | 'actor'>('media');
  const [idx, setIdx] = useState(0);

  const { data: mediaRes } = useQuery({
    queryKey: ['swipe-media'],
    queryFn: () => fetchBrowse({ sort: 'random', limit: 40 }),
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
  const curActor = actorList[idx % Math.max(1, actorList.length)];

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <SectionHeader title="划卡随心选" subtitle="像翻盲盒一样轻松发现下一部想看的影片或演员" />
        <div className="flex gap-1.5">
          <GlassCapsule size="sm" active={kind === 'media'} onClick={() => { setKind('media'); setIdx(0); }}>
            <Flame className="w-3.5 h-3.5" /> 划卡选片
          </GlassCapsule>
          <GlassCapsule size="sm" active={kind === 'actor'} onClick={() => { setKind('actor'); setIdx(0); }}>
            <Users className="w-3.5 h-3.5" /> 划卡选演员
          </GlassCapsule>
        </div>
      </div>

      {kind === 'media' && curMedia ? (
        <div className="max-w-lg mx-auto glass-card edge-light p-5 space-y-4">
          <div
            onClick={() => navigate(`/item/${curMedia.id}`)}
            className="relative aspect-[16/10] rounded-2xl overflow-hidden bg-black/50 cursor-pointer"
          >
            <img
              src={transport.resolveMediaUrl(curMedia.fanart || curMedia.poster)}
              alt={curMedia.title}
              className="w-full h-full object-cover"
            />
            <div className="absolute top-2.5 left-2.5">
              <MarkBadges marks={curMedia.marks} hasChapters={curMedia.has_chapters} size="sm" />
            </div>
          </div>
          <div className="space-y-1">
            <div className="text-xs font-bold text-[var(--ink)]">{curMedia.number}</div>
            <div className="text-base font-bold text-white line-clamp-2">{curMedia.title}</div>
            <div className="text-xs text-[var(--text-dim)]">{(curMedia.actors || []).join(' · ')}</div>
          </div>
          <div className="flex items-center justify-center gap-3 pt-1">
            <GlassCapsule size="md" onClick={() => setIdx((i) => i + 1)}>
              <SkipForward className="w-4 h-4" /> 下一部
            </GlassCapsule>
            <GlassCapsule
              size="md"
              onClick={async () => {
                await toggleWatchLater(curMedia.id, true);
                pushToast(`${curMedia.number} 已加入稍后再看`, 'accent');
                setIdx((i) => i + 1);
              }}
            >
              <Clock className="w-4 h-4" /> 稍后再看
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
      ) : kind === 'actor' && curActor ? (
        <div className="max-w-sm mx-auto glass-card edge-light p-6 text-center space-y-4">
          <div
            onClick={() => navigate(`/actors/${curActor.id}`)}
            className="w-44 h-44 mx-auto rounded-full overflow-hidden border-2 border-[var(--accent-2)] bg-black/40 cursor-pointer"
          >
            {curActor.image || curActor.avatar ? (
              <img src={transport.resolveMediaUrl(curActor.image || curActor.avatar)} alt={curActor.name} className="w-full h-full object-cover" />
            ) : null}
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
        <EmptyGlassState title="暂无可划卡片源" />
      )}
    </div>
  );
};

/* =========================================================================
 * 4. 自建虚拟分类管理（继承旧仓 SelfFacetPage）
 * ========================================================================= */
export const VirtualFacetsPanel: React.FC = () => {
  const { pushToast } = useApp();
  const [kind, setKind] = useState<'tag' | 'series' | 'studio'>('tag');
  const [name, setName] = useState('');
  const { data: list = [], refetch } = useQuery({
    queryKey: ['v1-virtual-facets'],
    queryFn: fetchVirtualFacets,
    enabled: !transport.isDemoMode(),
  });

  return (
    <div className="glass-card p-6 space-y-4">
      <SectionHeader
        title="自建虚拟分类（Self Facets）"
        badge={`${list.length} 个`}
        subtitle="无需改动原片 NFO，自由创建专属个人标签/系列/厂牌分类层"
      />
      <div className="flex flex-wrap gap-2 text-xs">
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value as typeof kind)}
          className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
        >
          <option value="tag" className="bg-[#161215]">虚拟标签</option>
          <option value="series" className="bg-[#161215]">虚拟系列</option>
          <option value="studio" className="bg-[#161215]">虚拟厂牌</option>
        </select>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="输入自建分类名称…"
          className="flex-1 min-w-[200px] px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
        />
        <PrimaryCta
          size="sm"
          disabled={!name.trim()}
          onClick={async () => {
            await createVirtualFacet(kind, name.trim());
            setName('');
            pushToast('自建虚拟分类已创建', 'accent');
            await refetch();
          }}
        >
          <Plus className="w-3.5 h-3.5" /> 新建分类
        </PrimaryCta>
      </div>
      {list.length === 0 ? (
        <EmptyGlassState icon={<FolderPlus className="w-6 h-6" />} title="暂未创建自定义虚拟分类" />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3">
          {list.map((vf, i) => (
            <div key={`${String(vf.kind)}-${String(vf.name)}-${i}`} className="px-4 py-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between text-xs">
              <div>
                <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] mr-2">
                  {String(vf.kind)}
                </span>
                <span className="font-semibold text-white">{String(vf.name)}</span>
              </div>
              <button
                type="button"
                onClick={async () => {
                  await deleteVirtualFacet(String(vf.kind), String(vf.name));
                  pushToast('已删除该虚拟分类', 'info');
                  await refetch();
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
