import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { RotateCcw, Search, SlidersHorizontal, Sparkles, Users, X } from 'lucide-react';
import { fetchActors, fetchBrowse, fetchCastFind, fetchClientConfig } from '@/api/client';
import { fetchTopFacetSuggestions } from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import type { ActorItem } from '@/types/amane';

const MARKS = ['中字', '无码', '破解', '流出'];

export const AdvancedFilterPage: React.FC = () => {
  const { setSearchOpen } = useApp();
  const [actorQuery, setActorQuery] = useState('');
  const [pickedActors, setPickedActors] = useState<ActorItem[]>([]);
  const [femaleN, setFemaleN] = useState<number[]>([]);
  const [maleN, setMaleN] = useState<number[]>([]);
  const [libraryIds, setLibraryIds] = useState<number[]>([]);
  const [marks, setMarks] = useState<string[]>([]);
  const [minRating, setMinRating] = useState(0);
  const [yearFrom, setYearFrom] = useState('');
  const [yearTo, setYearTo] = useState('');
  const [selectedTag, setSelectedTag] = useState('');
  const [directorExclude, setDirectorExclude] = useState('');
  const [q, setQ] = useState('');

  const { data: cfg } = useQuery({ queryKey: ['client-config'], queryFn: fetchClientConfig });
  const { data: topTags = [] } = useQuery({
    queryKey: ['v1-top-facets-tag'],
    queryFn: () => fetchTopFacetSuggestions('tag', '', 20),
  });
  const { data: actorRes } = useQuery({
    queryKey: ['adv-actor-search', actorQuery],
    queryFn: () => fetchActors({ q: actorQuery, limit: 12 }),
    enabled: actorQuery.trim().length > 0,
  });

  const usingCast = pickedActors.length > 0 || femaleN.length > 0 || maleN.length > 0;

  const { data: results, isLoading } = useQuery({
    queryKey: [
      'advanced-filter',
      {
        actorIds: pickedActors.map((a) => a.id),
        femaleN,
        maleN,
        libraryIds,
        marks,
        minRating,
        yearFrom,
        yearTo,
        selectedTag,
        q,
      },
    ],
    queryFn: () => {
      if (usingCast) {
        return fetchCastFind({
          actorIds: pickedActors.map((a) => a.id),
          femaleN,
          maleN,
          limit: 60,
        });
      }
      return fetchBrowse({
        q,
        libraryIds,
        marks,
        minRating,
        yearFrom: yearFrom || undefined,
        yearTo: yearTo || undefined,
        facetKind: selectedTag ? 'tag' : undefined,
        facetName: selectedTag || undefined,
        limit: 60,
      });
    },
  });

  const items = useMemo(() => {
    const raw = results?.items ?? [];
    if (!directorExclude.trim()) return raw;
    const ex = directorExclude.trim().toLowerCase();
    return raw.filter((m) => !(m.director || '').toLowerCase().includes(ex));
  }, [results, directorExclude]);

  const toggleNum = (arr: number[], n: number, set: React.Dispatch<React.SetStateAction<number[]>>) => {
    set(arr.includes(n) ? arr.filter((x) => x !== n) : [...arr, n]);
  };

  const resetAll = () => {
    setPickedActors([]);
    setFemaleN([]);
    setMaleN([]);
    setLibraryIds([]);
    setMarks([]);
    setMinRating(0);
    setYearFrom('');
    setYearTo('');
    setSelectedTag('');
    setDirectorExclude('');
    setQ('');
  };

  return (
    <div className="space-y-6">
      <AmbientBackdrop />

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <h1 className="text-2xl font-bold text-white tracking-tight flex items-center gap-2">
            <SlidersHorizontal className="w-6 h-6 text-[var(--ink)]" /> 高级筛选
          </h1>
          <p className="text-xs text-[var(--text-dim)]">
            结构化精确组合条件（多演员共演、人数、年份、标签与片库）；想直接用大白话描述剧情或画面找片，请点右侧「自然语言搜全库」
          </p>
        </div>
        <div className="flex items-center gap-2">
          <GlassCapsule size="sm" onClick={() => setSearchOpen(true)}>
            <Search className="w-3.5 h-3.5 text-[var(--ink)]" /> 切到自然语言搜全库
          </GlassCapsule>
          <GlassCapsule size="sm" onClick={resetAll}>
            <RotateCcw className="w-3.5 h-3.5" /> 清空全部条件
          </GlassCapsule>
        </div>
      </div>

      {/* 条件组合面板 */}
      <div className="glass-card p-6 space-y-5 text-xs">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          {/* 多演员共演交集 */}
          <div className="space-y-2.5">
            <div className="font-semibold text-[var(--ink)] flex items-center gap-1.5">
              <Users className="w-3.5 h-3.5" /> 多演员共演交集筛选
            </div>
            <input
              value={actorQuery}
              onChange={(e) => setActorQuery(e.target.value)}
              placeholder="输入演员名检索并点击加入交集…"
              className="w-full px-3.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            {(actorRes?.items || []).length > 0 && actorQuery.trim() ? (
              <div className="flex flex-wrap gap-1.5">
                {(actorRes?.items || []).slice(0, 8).map((a) => (
                  <GlassCapsule
                    key={a.id}
                    size="sm"
                    onClick={() => {
                      if (!pickedActors.some((x) => x.id === a.id)) {
                        setPickedActors((prev) => [...prev, a]);
                      }
                      setActorQuery('');
                    }}
                  >
                    + {a.name}
                  </GlassCapsule>
                ))}
              </div>
            ) : null}
            {pickedActors.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {pickedActors.map((a) => (
                  <span
                    key={a.id}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.4)]"
                  >
                    {a.name}
                    <button type="button" onClick={() => setPickedActors((p) => p.filter((x) => x.id !== a.id))} className="cursor-pointer">
                      <X className="w-3 h-3" />
                    </button>
                  </span>
                ))}
              </div>
            ) : null}

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <span className="text-[var(--text-dim)]">女演员数：</span>
              {[1, 2, 3, 4].map((n) => (
                <GlassCapsule key={`f-${n}`} size="sm" active={femaleN.includes(n)} onClick={() => toggleNum(femaleN, n, setFemaleN)}>
                  {n === 4 ? '4人+' : `${n} 人`}
                </GlassCapsule>
              ))}
              <span className="text-[var(--text-dim)] ml-2">男演员数：</span>
              {[1, 2, 3].map((n) => (
                <GlassCapsule key={`m-${n}`} size="sm" active={maleN.includes(n)} onClick={() => toggleNum(maleN, n, setMaleN)}>
                  {n === 3 ? '3人+' : `${n} 人`}
                </GlassCapsule>
              ))}
            </div>
          </div>

          {/* 关键词 / 片库多选 / 标记 / 评分 / 年份 / 排除导演 */}
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="关键词 / 番号…" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
              <input value={directorExclude} onChange={(e) => setDirectorExclude(e.target.value)} placeholder="排除导演名…" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[var(--text-dim)] mr-1">多库：</span>
              {(cfg?.libraries || []).map((lib) => (
                <GlassCapsule
                  key={lib.id}
                  size="sm"
                  active={libraryIds.includes(lib.id)}
                  onClick={() => toggleNum(libraryIds, lib.id, setLibraryIds)}
                >
                  {lib.name}
                </GlassCapsule>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[var(--text-dim)] mr-1">标记与评分：</span>
              {MARKS.map((mk) => (
                <GlassCapsule
                  key={mk}
                  size="sm"
                  active={marks.includes(mk)}
                  onClick={() => setMarks((p) => (p.includes(mk) ? p.filter((x) => x !== mk) : [...p, mk]))}
                >
                  {mk}
                </GlassCapsule>
              ))}
              {[4, 5].map((r) => (
                <GlassCapsule key={r} size="sm" active={minRating === r} onClick={() => setMinRating(minRating === r ? 0 : r)}>
                  ★ {r}+
                </GlassCapsule>
              ))}
            </div>

            <div className="flex items-center gap-2">
              <span className="text-[var(--text-dim)]">年份区间：</span>
              <input value={yearFrom} onChange={(e) => setYearFrom(e.target.value)} placeholder="2020" className="w-24 px-2.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
              <span className="text-[var(--text-faint)]">—</span>
              <input value={yearTo} onChange={(e) => setYearTo(e.target.value)} placeholder="2026" className="w-24 px-2.5 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
          </div>
        </div>

        {/* 高频 Top-20 标签联想 */}
        {topTags.length > 0 ? (
          <div className="pt-3 border-t border-[var(--stroke)] space-y-2">
            <div className="text-[11px] text-[var(--text-dim)] flex items-center gap-1">
              <Sparkles className="w-3 h-3 text-[var(--ink)]" /> 高频 Top-20 分类标签直选
            </div>
            <div className="flex flex-wrap gap-1.5">
              {topTags.map((t) => (
                <GlassCapsule
                  key={t.name}
                  size="sm"
                  active={selectedTag === t.name}
                  onClick={() => setSelectedTag(selectedTag === t.name ? '' : t.name)}
                >
                  {t.name} ({t.count})
                </GlassCapsule>
              ))}
            </div>
          </div>
        ) : null}
      </div>

      {/* 结果网格 */}
      <section className="space-y-4">
        <SectionHeader
          title="组合筛选结果"
          badge={`${results?.total ?? items.length} 部`}
          subtitle={isLoading ? '正在跨库检索…' : '卡片标题与状态标记全端统一渲染'}
        />
        {!isLoading && items.length === 0 ? (
          <EmptyGlassState
            title="未命中符合全部条件的影片"
            desc="可适当减少交集条件或点击右上角清空条件"
            action={<PrimaryCta size="sm" onClick={resetAll}>重置筛选</PrimaryCta>}
          />
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
            {items.map((m) => (
              <PosterCard key={m.id} item={m} list={items} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
};
