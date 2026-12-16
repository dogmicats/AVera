import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookmarkPlus, RotateCcw, SlidersHorizontal, Sparkles, Users, X } from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { fetchActorDetail, fetchActors, fetchBrowse, fetchClientConfig, type BrowseQueryParams } from '@/api/client';
import { createSmartGroupV1, fetchTopFacetSuggestionsPage } from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import {
  AmbientBackdrop, EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader, SkeletonBlock,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';
import type { ActorItem, MediaItem } from '@/types/amane';

const pageSize = 48;
const MARKS = ['中字', '无码', '破解', 'LTX', '流出'];
const STATES = { unwatched: '未看', watched: '已看', fav: '收藏' };
const SORTS = { recent: '最新入库', release: '发行日期', score: '评分最高', duration: '片长', random: '随机' };
const AGES = [
  { label: '18-22', min: 18, max: 22 },
  { label: '23-27', min: 23, max: 27 },
  { label: '28-35', min: 28, max: 35 },
  { label: '35+', min: 35, max: undefined },
];
const SOURCES = { studio: '厂牌', series: '系列', director: '导演', directorExclude: '排除导演' };
const INPUT = 'min-w-0 w-full rounded-xl border border-[var(--stroke)] bg-[var(--bg-raised)] px-3 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-dim)] focus:border-[var(--ink)] focus:outline-none';
const ROW = 'flex flex-wrap items-center gap-1.5';
const SWITCH = 'relative h-5 w-9 shrink-0 cursor-pointer appearance-none rounded-full bg-[var(--stroke-hi)] transition-colors checked:bg-[var(--ink)] disabled:cursor-default disabled:opacity-50 after:absolute after:left-0.5 after:top-0.5 after:size-4 after:rounded-full after:bg-[var(--text-primary)] after:transition-transform checked:after:translate-x-4 checked:after:bg-[var(--on-accent)]';
const STRIP = 'flex flex-wrap items-center gap-2 py-1 [&>button]:shrink-0';
const GRID = 'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4';

const initialFilters = {
  q: '', actors: [] as ActorItem[], sort: 'recent', contentType: '',
  state: '' as '' | keyof typeof STATES, marks: [] as string[], minRating: 0,
  femaleN: [] as number[], maleN: [] as number[], femaleMin: 0, maleMin: 0,
  age: '', tagNames: [] as string[], yearFrom: '', yearTo: '',
  studio: '', series: '', director: '', directorExclude: '', libraryIds: [] as number[],
};
type Filters = typeof initialFilters;
const RECENT_TWO_YEARS = String(new Date().getFullYear() - 1);
const RECIPES: { name: string; filters: Partial<Filters> }[] = [
  { name: '高分未看中字', filters: { state: 'unwatched', marks: ['中字'], minRating: 4 } },
  { name: '单女精品', filters: { femaleN: [1], marks: ['中字'] } },
  { name: '近两年新作', filters: { yearFrom: RECENT_TWO_YEARS, yearTo: '' } },
  { name: '破解', filters: { marks: ['破解'] } },
  { name: '女演员 2–3 人', filters: { femaleN: [2, 3] } },
];

function toggle<T>(list: T[], value: T) {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

function useDebounced(value: string) {
  const [ready, setReady] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setReady(value), 250);
    return () => window.clearTimeout(timer);
  }, [value]);
  return ready;
}

function browseParams(f: Filters): BrowseQueryParams {
  const age = AGES.find((a) => a.label === f.age);
  return {
    q: f.q.trim(), actorIds: f.actors.map((a) => a.id), contentType: f.contentType,
    state: f.state, marks: f.marks, minRating: f.minRating, libraryIds: f.libraryIds,
    femaleN: f.femaleN, femaleMin: f.femaleMin || undefined,
    maleN: f.maleN, maleMin: f.maleMin || undefined,
    castAgeMin: age?.min, castAgeMax: age?.max, tagNames: f.tagNames,
    yearFrom: f.yearFrom || undefined, yearTo: f.yearTo || undefined,
    studio: f.studio.trim(), series: f.series.trim(), director: f.director.trim(),
    sort: f.sort === 'duration' ? 'runtime' : f.sort, order: 'desc',
  };
}

// Only collect IDs/keys, never cache an entire library of poster cards. Random
// order isn't stable between offset requests, so enumerate membership by date.
async function collectMatches<T>(params: BrowseQueryParams, pick: (item: MediaItem) => T, signal?: AbortSignal) {
  const values = new Set<T>();
  let offset = 0;
  do {
    signal?.throwIfAborted();
    const { items, total } = await fetchBrowse({ ...params, sort: 'recent', limit: 200, offset });
    items.forEach((item) => values.add(pick(item)));
    offset += items.length;
    if (offset >= total) break;
    if (!items.length) throw new Error('Incomplete browse results');
  } while (true);
  return values;
}

// The compat cards omit director. Subtract the matching IDs locally and
// remember how far each visible page advanced in the unfiltered stream.
async function browsePage(
  params: BrowseQueryParams, offset: number, excluded: Set<number>, signal: AbortSignal, previousIds: number[],
) {
  const items: MediaItem[] = [];
  let cursor = offset;
  let total = Infinity;
  const seen = new Set(previousIds);
  // Random requests reshuffle the whole result on each call. Draw once per
  // page, then fill any gaps from a stable stream without repeating a card.
  const random = params.sort === 'random';
  if (random) {
    const draw = await fetchBrowse({ ...params, limit: pageSize, offset: previousIds.length });
    total = draw.total;
    for (const item of draw.items) {
      if (!excluded.has(item.id) && !seen.has(item.id)) {
        items.push(item);
        seen.add(item.id);
      }
    }
  }
  while (cursor < total && items.length < pageSize && seen.size + excluded.size < total) {
    signal.throwIfAborted();
    const result = await fetchBrowse({ ...params, sort: random ? 'recent' : params.sort, limit: pageSize, offset: cursor });
    total = result.total;
    for (const item of result.items) {
      cursor++;
      if (!excluded.has(item.id) && !seen.has(item.id)) items.push(item);
      if (items.length === pageSize) break;
    }
    if (!result.items.length) break;
  }
  return { items, total: Math.max(0, total - excluded.size), nextOffset: cursor };
}

function errorText(error: unknown, fallback: string) {
  if (error instanceof TransportError) {
    if (error.status === 401) return '登录已过期，请重新登录后重试';
    if (error.status === 403) return '当前账号没有操作权限，请联系管理员授权';
  }
  return fallback;
}

function Pill({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <GlassCapsule size="sm" active={active} aria-pressed={active} onClick={onClick}>
      {children}
    </GlassCapsule>
  );
}

export const AdvancedFilterPage: React.FC = () => {
  const { authUser, pushToast } = useApp();
  const isAdmin = authUser?.role === 'admin';
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const [f, setFilters] = useState(initialFilters);
  const [more, setMore] = useState(false);
  const [actorQuery, setActorQuery] = useState('');
  const [tagQuery, setTagQuery] = useState('');
  const [history, setHistory] = useState<{ nextOffset: number; ids: number[] }[]>([]);
  const resultsRef = useRef<HTMLElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState('');
  const [pinned, setPinned] = useState(true);
  const [isPrivate, setPrivate] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');

  // 支持从演员详情页跳入 /advanced-filter?actor_id=xxx 自动带入该演员
  const initActorId = Number(searchParams.get('actor_id') || 0);
  useEffect(() => {
    if (!Number.isInteger(initActorId) || initActorId <= 0) return;
    let alive = true;
    void fetchActorDetail(initActorId)
      .then((detail) => {
        if (!alive || !detail) return;
        const item: ActorItem = {
          id: detail.id,
          name: detail.name,
          avatar: detail.avatar,
          count: detail.count,
        };
        setFilters((prev) =>
          prev.actors.some((a) => a.id === item.id) ? prev : { ...prev, actors: [item, ...prev.actors] },
        );
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [initActorId]);

  function update(patch: Partial<Filters>) {
    setFilters((prev) => ({ ...prev, ...patch }));
    setHistory([]);
  }

  function replaceFilters(patch: Partial<Filters> = {}) {
    update({ ...initialFilters, ...patch });
    setActorQuery('');
    setTagQuery('');
  }

  const actorTerm = useDebounced(actorQuery.trim());
  const tagTerm = useDebounced(tagQuery.trim());
  const exclude = f.directorExclude.trim();
  const debouncedQ = useDebounced(f.q);
  const debouncedExclude = useDebounced(exclude);
  const debouncedStudio = useDebounced(f.studio);
  const debouncedSeries = useDebounced(f.series);
  const debouncedDirector = useDebounced(f.director);
  const config = useQuery({ queryKey: ['client-config'], queryFn: fetchClientConfig });
  const cfg = config.data;
  const tags = useInfiniteQuery({
    queryKey: ['v1-top-facets-tag', tagTerm],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => fetchTopFacetSuggestionsPage('tag', tagTerm, 60, pageParam),
    getNextPageParam: (last, pages) => (last.has_more ? pages.length * 60 : undefined),
    enabled: more && tagTerm === tagQuery.trim(),
  });
  const tagList = useMemo(
    () => (tags.data?.pages ?? []).flatMap((pg) => pg.items),
    [tags.data],
  );
  const tagTotal = tags.data?.pages?.[0]?.total ?? tagList.length;
  const actors = useQuery({
    queryKey: ['adv-actor-search', actorTerm],
    queryFn: () => fetchActors({ q: actorTerm, limit: 12 }),
    enabled: !!actorTerm && actorTerm === actorQuery.trim(),
  });
  const suggestions = actors.data?.items.filter((a) => !f.actors.some((picked) => picked.id === a.id)) ?? [];

  const params = useMemo(
    () => ({
      ...browseParams({
        ...f,
        q: debouncedQ,
        studio: debouncedStudio,
        series: debouncedSeries,
        director: debouncedDirector,
      }),
      ...(debouncedExclude ? { excludeDirector: debouncedExclude } : {}),
    }),
    [f, debouncedQ, debouncedStudio, debouncedSeries, debouncedDirector, debouncedExclude],
  );
  const page = history.length + 1;
  const offset = history.at(-1)?.nextOffset ?? 0;
  const previousIds = f.sort === 'random' ? history.flatMap((entry) => entry.ids) : [];
  const results = useQuery({
    queryKey: ['advanced-filter', params, offset, previousIds],
    queryFn: ({ signal }) => browsePage(params, offset, new Set(), signal, previousIds),
    staleTime: f.sort === 'random' ? Infinity : 0,
  });
  const error = results.error;
  const items = results.data?.items ?? [];
  const total = results.data?.total;
  const pages = Math.max(1, Math.ceil((total ?? 0) / pageSize));
  const hitLabel = error ? '暂时无法统计' : total === undefined ? '正在筛选…' : `命中 ${total} 部`;

  const chips: { label: string; remove: () => void; advanced: boolean }[] = [];
  function chip(label: string, patch: Partial<Filters>, advanced = false) {
    chips.push({ label, remove: () => update(patch), advanced });
  }
  if (params.q) chip(`关键词: ${params.q}`, { q: '' });
  if (f.contentType) {
    const channel = cfg?.content_types?.find((c) => c.key === f.contentType);
    chip(`大类: ${channel?.label ?? f.contentType}`, { contentType: '' });
  }
  for (const actor of f.actors) chip(`演员: ${actor.name}`, { actors: f.actors.filter((a) => a.id !== actor.id) });
  if (f.state) chip(STATES[f.state], { state: '' });
  for (const mark of f.marks) chip(mark, { marks: toggle(f.marks, mark) });
  if (f.minRating) chip(f.minRating === 4 ? '★4+' : '★5', { minRating: 0 });
  for (const n of f.femaleN) chip(`女演员: ${n}人`, { femaleN: toggle(f.femaleN, n) }, true);
  for (const n of f.maleN) chip(`男演员: ${n}人`, { maleN: toggle(f.maleN, n) }, true);
  if (f.femaleMin) chip('女演员: 4人+', { femaleMin: 0 }, true);
  if (f.maleMin) chip('男演员: 3人+', { maleMin: 0 }, true);
  if (f.age) chip(`出演年龄: ${f.age}`, { age: '' }, true);
  for (const tag of f.tagNames) chip(`标签: ${tag}`, { tagNames: toggle(f.tagNames, tag) }, true);
  if (f.yearFrom || f.yearTo) {
    chip(`年份: ${f.yearFrom || '不限'} — ${f.yearTo || '不限'}`, { yearFrom: '', yearTo: '' }, true);
  }
  const sourceFields = Object.keys(SOURCES) as (keyof typeof SOURCES)[];
  for (const key of sourceFields) {
    if (f[key].trim()) chip(`${SOURCES[key]}: ${f[key].trim()}`, { [key]: '' }, true);
  }
  for (const id of f.libraryIds) {
    const lib = cfg?.libraries?.find((l) => l.id === id);
    chip(`文件夹: ${lib?.name ?? id}`, { libraryIds: toggle(f.libraryIds, id) }, true);
  }
  const active = chips.length > 0;
  const advancedCount = chips.filter((c) => c.advanced).length;
  const recipe = RECIPES.find((r) =>
    JSON.stringify({ ...initialFilters, ...r.filters, sort: f.sort }) === JSON.stringify(f),
  );

  // Group rules only support a subset of browse predicates. Save exact members
  // for the rest, since an ignored rule could expose or hide unrelated titles.
  const libraryKeys = cfg?.libraries?.filter((l) => f.libraryIds.includes(l.id) && l.key).map((l) => l.key) ?? [];
  const snapshot = !!(f.actors.length || f.femaleN.length || f.maleN.length || f.femaleMin || f.maleMin ||
    f.age || f.yearFrom || f.yearTo || params.director || exclude || params.q || params.studio || params.series ||
    f.libraryIds.length > 1 || libraryKeys.length !== f.libraryIds.length);

  function openSave() {
    setName((recipe?.name ?? chips.slice(0, 2).map((c) => c.label).join(' · ')).slice(0, 80));
    setPrivate(false);
    setPinned(true);
    setSaveError('');
    dialog.current?.showModal();
    dialog.current?.querySelector('input')?.select();
  }

  async function saveGroup(event: React.FormEvent) {
    event.preventDefault();
    if (saving || !name.trim() || total === undefined || error) return;
    setSaving(true);
    setSaveError('');
    try {
      // The groups endpoint also accepts include_keys and default_sort. The
      // shared helper forwards its payload verbatim but declares fewer fields.
      const payload: Parameters<typeof createSmartGroupV1>[0] & { include_keys?: string[]; default_sort?: string } = {
        name: name.trim(), pinned: !isPrivate && pinned,
        visibility_mode: isPrivate ? 'private' : 'normal',
        default_sort: params.sort,
        filter: {},
      };
      if (snapshot) {
        const keys = page === 1 && items.length === total
          ? new Set(items.map((item) => item.canonical_key))
          : await collectMatches(params, (item) => item.canonical_key);
        const members = Array.from(keys).filter((key): key is string => !!key);
        if (members.length !== total) {
          setSaveError('片库内容有变化或影片信息不完整，请刷新筛选结果后再保存');
          return;
        }
        payload.include_keys = members;
      } else {
        payload.filter = {
          content_types: f.contentType ? [f.contentType] : undefined,
          libraries: libraryKeys.length ? libraryKeys : undefined,
          marks: f.marks.length ? f.marks : undefined,
          min_rating: f.minRating || undefined, state: f.state || undefined,
          tags: f.tagNames.length ? f.tagNames : undefined,
        };
      }
      const response = await createSmartGroupV1(payload);
      if (!response.ok) throw new Error('Group creation failed');
      void queryClient.invalidateQueries({ queryKey: ['smart-groups'] });
      void queryClient.invalidateQueries({ queryKey: ['home'] });
      dialog.current?.close();
      pushToast('分组已保存', 'accent');
    } catch (err) {
      setSaveError(errorText(err, '分组未能保存，请检查连接后重试'));
    } finally {
      setSaving(false);
    }
  }

  function counts(female: boolean) {
    const exact = female ? 'femaleN' : 'maleN';
    const minimum = female ? 'femaleMin' : 'maleMin';
    const threshold = female ? 4 : 3;
    return (
      <div className={ROW}>
        <span className="text-[var(--text-dim)]">{female ? '女演员数' : '男演员数'}</span>
        {(female ? [1, 2, 3] : [1, 2]).map((n) => (
          <Pill key={n} active={f[exact].includes(n)}
            onClick={() => update({ [exact]: toggle(f[exact], n), [minimum]: 0 })}>
            {n}人
          </Pill>
        ))}
        <Pill active={f[minimum] === threshold}
          onClick={() => update({ [minimum]: f[minimum] ? 0 : threshold, [exact]: [] })}>
          {threshold}人+
        </Pill>
      </div>
    );
  }

  return (
    <div className="min-w-0 space-y-3 text-[var(--text-primary)]">
      <AmbientBackdrop />
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold tracking-tight">高级筛选</h1>
        <div className={ROW}>
          {active && isAdmin && (
            <PrimaryCta size="sm" onClick={openSave}>
              <BookmarkPlus className="size-3.5" /> 保存为分组
            </PrimaryCta>
          )}
          {active && (
            <GlassCapsule size="sm" onClick={() => replaceFilters()}>
              <RotateCcw className="size-3.5" /> 清空
            </GlassCapsule>
          )}
        </div>
      </header>

      <div className={STRIP} role="group" aria-label="快捷筛选">
        <Sparkles className="size-4 shrink-0 text-[var(--ink)]" />
        {RECIPES.map((r) => (
          <Pill key={r.name} active={recipe === r}
            onClick={() => replaceFilters({ ...(recipe === r ? {} : r.filters), sort: f.sort })}>
            {r.name}
          </Pill>
        ))}
      </div>

      <div className="glass-card p-4 space-y-3 text-xs">
        <div className="grid grid-cols-2 items-center gap-2 lg:grid-cols-[1fr_1fr_auto_auto]">
          <input type="search" aria-label="关键词 / 番号" placeholder="关键词 / 番号…" className={INPUT}
            value={f.q} onChange={(e) => update({ q: e.target.value })} />
          <input type="search" aria-label="搜索并添加演员" placeholder="搜索并添加演员…" className={INPUT}
            value={actorQuery} onChange={(e) => setActorQuery(e.target.value)} />
          <select aria-label="排序" className={INPUT} value={f.sort} onChange={(e) => update({ sort: e.target.value })}>
            {Object.entries(SORTS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <GlassCapsule active={more || advancedCount > 0} aria-expanded={more} aria-controls="advanced-options"
            onClick={() => setMore(!more)}>
            <SlidersHorizontal className="size-4" /> 更多条件
            {advancedCount > 0 && (
              <span className="rounded-full bg-[var(--soft)] px-1.5 text-xs text-[var(--ink)]">{advancedCount}</span>
            )}
          </GlassCapsule>
        </div>

        {actorQuery.trim() && (
          <div className={ROW} aria-live="polite">
            {actorTerm !== actorQuery.trim() || actors.isLoading ? '正在查找演员…' : actors.error ? (
              <GlassCapsule size="sm" onClick={() => void actors.refetch()}>演员加载失败，重试</GlassCapsule>
            ) : suggestions.length === 0 ? '没有其他匹配的演员' : suggestions.map((a) => (
              <GlassCapsule key={a.id} size="sm" onClick={() => {
                if (f.actors.length >= 20) return pushToast('最多同时筛选 20 位演员');
                update({ actors: [...f.actors, a] });
                setActorQuery('');
              }}>
                <span className="relative grid size-5 place-items-center overflow-hidden rounded-full bg-[var(--soft)]">
                  <Users className="size-3" />
                  {(a.image || a.avatar) && (
                    <img src={transport.resolveMediaUrl(a.image || a.avatar)} alt=""
                      className="absolute inset-0 size-full object-cover" onError={(e) => { e.currentTarget.hidden = true; }} />
                  )}
                </span>
                {a.name}
              </GlassCapsule>
            ))}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <div className={ROW}>
            <span className="text-[var(--text-dim)]">大类</span>
            <Pill active={!f.contentType} onClick={() => update({ contentType: '' })}>全部</Pill>
            {cfg?.content_types?.map((c) => (
              <Pill key={c.key} active={f.contentType === c.key}
                onClick={() => update({ contentType: f.contentType === c.key ? '' : c.key })}>{c.label}</Pill>
            ))}
            {config.isError && (
              <GlassCapsule size="sm" onClick={() => void config.refetch()}>重试加载大类和文件夹</GlassCapsule>
            )}
          </div>
          <div className={ROW}>
            <span className="text-[var(--text-dim)]">状态</span>
            {(Object.keys(STATES) as (keyof typeof STATES)[]).map((key) => (
              <Pill key={key} active={f.state === key}
                onClick={() => update({ state: f.state === key ? '' : key })}>{STATES[key]}</Pill>
            ))}
          </div>
          <div className={ROW}>
            <span className="text-[var(--text-dim)]">标记</span>
            {MARKS.map((mark) => (
              <Pill key={mark} active={f.marks.includes(mark)}
                onClick={() => update({ marks: toggle(f.marks, mark) })}>{mark}</Pill>
            ))}
            <span className="mx-1 h-4 border-l border-[var(--stroke)]" />
            {[4, 5].map((n) => (
              <Pill key={n} active={f.minRating === n}
                onClick={() => update({ minRating: f.minRating === n ? 0 : n })}>{n === 4 ? '★4+' : '★5'}</Pill>
            ))}
          </div>
        </div>

        {more && (
          <section id="advanced-options" aria-label="更多精细条件"
            className="grid gap-5 rounded-2xl border border-[var(--stroke)] bg-[var(--bg-root)] p-4 lg:grid-cols-2">
            <div className="min-w-0 space-y-2.5">
              <h2 className="text-sm font-semibold text-[var(--ink)]">阵容</h2>
              {counts(true)}
              {counts(false)}
              <div className={ROW}>
                <span className="text-[var(--text-dim)]">出演年龄</span>
                {AGES.map(({ label }) => (
                  <Pill key={label} active={f.age === label}
                    onClick={() => update({ age: f.age === label ? '' : label })}>{label}</Pill>
                ))}
              </div>
              <h2 className="pt-2 text-sm font-semibold text-[var(--ink)]">出处</h2>
              <div className="flex items-center gap-2">
                <span className="shrink-0 text-[var(--text-dim)]">发行年份</span>
                <input className={INPUT} aria-label="起始年份" placeholder="起始年份" inputMode="numeric" maxLength={4}
                  value={f.yearFrom} onChange={(e) => update({ yearFrom: e.target.value.replace(/\D/g, '') })} />
                <span>—</span>
                <input className={INPUT} aria-label="结束年份" placeholder="结束年份" inputMode="numeric" maxLength={4}
                  value={f.yearTo} onChange={(e) => update({ yearTo: e.target.value.replace(/\D/g, '') })} />
              </div>
              <div className="grid grid-cols-2 gap-2">
                {sourceFields.map((key) => (
                  <input key={key} className={INPUT} placeholder={SOURCES[key]} aria-label={SOURCES[key]}
                    value={f[key]} onChange={(e) => update({ [key]: e.target.value })} />
                ))}
              </div>
              <div className={ROW}>
                <span className="text-[var(--text-dim)]">指定文件夹</span>
                {cfg?.libraries?.map((lib) => (
                  <Pill key={lib.id} active={f.libraryIds.includes(lib.id)} onClick={() => {
                    const libraryIds = toggle(f.libraryIds, lib.id);
                    if (libraryIds.length > 12) return pushToast('最多同时筛选 12 个文件夹');
                    update({ libraryIds });
                  }}>{lib.name}</Pill>
                ))}
                {cfg && !cfg.libraries?.length && '暂无可选文件夹'}
              </div>
            </div>
            <div className="min-w-0 space-y-2.5">
              <h2 className="text-sm font-semibold text-[var(--ink)]">多标签交集</h2>
              <input type="search" className={INPUT} aria-label="筛选标签" placeholder="筛选标签…"
                value={tagQuery} onChange={(e) => setTagQuery(e.target.value)} />
              <div
                className={`${ROW} max-h-52 overflow-y-auto pr-1`}
                aria-live="polite"
                onScroll={(e) => {
                  const el = e.currentTarget;
                  if (el.scrollHeight - el.scrollTop - el.clientHeight < 48 && tags.hasNextPage && !tags.isFetchingNextPage) {
                    void tags.fetchNextPage();
                  }
                }}
              >
                {tagTerm !== tagQuery.trim() || tags.isLoading ? '正在查找标签…' : tags.error ? (
                  <GlassCapsule size="sm" onClick={() => void tags.refetch()}>标签加载失败，重试</GlassCapsule>
                ) : !tagList.length ? '没有匹配的标签' : (
                  <>
                    {tagList.map((t) => (
                      <Pill key={t.name} active={f.tagNames.includes(t.name)} onClick={() => {
                        const tagNames = toggle(f.tagNames, t.name);
                        if (tagNames.length > 12) return pushToast('最多同时筛选 12 个标签');
                        update({ tagNames });
                      }}>
                        {t.name} <span className="text-[var(--text-dim)] tabular-nums">{t.count}</span>
                      </Pill>
                    ))}
                    {tags.hasNextPage ? (
                      <GlassCapsule
                        size="sm"
                        disabled={tags.isFetchingNextPage}
                        onClick={() => void tags.fetchNextPage()}
                      >
                        {tags.isFetchingNextPage ? '加载中…' : `更多标签 (${tagList.length}/${tagTotal})`}
                      </GlassCapsule>
                    ) : null}
                  </>
                )}
              </div>
            </div>
          </section>
        )}
      </div>

      {active && (
        <div className={STRIP} role="group" aria-label="已选条件">
          {chips.map(({ label, remove }, i) => (
            <GlassCapsule key={`${label}-${i}`} size="sm" active onClick={remove} aria-label={`移除${label}`}>
              <span className="max-w-56 truncate">{label}</span><X className="size-3" />
            </GlassCapsule>
          ))}
        </div>
      )}

      <section ref={resultsRef} className="scroll-mt-20 space-y-4" aria-busy={results.isLoading}>
        <div aria-live="polite"><SectionHeader title={hitLabel} /></div>
        {error ? (
          <EmptyGlassState title="未能加载影片" desc={errorText(error, '请检查连接后重试，已选条件会保留')}
            action={<PrimaryCta size="sm" onClick={() => void results.refetch()}>重试</PrimaryCta>} />
        ) : !results.data ? (
          <div className={GRID}>
            {Array.from({ length: 6 }, (_, i) => <SkeletonBlock key={i} className="aspect-[2/3]" />)}
          </div>
        ) : items.length ? (
          <div className={GRID}>
            {items.map((m) => <PosterCard key={m.id} item={m} list={items} />)}
          </div>
        ) : (
          <EmptyGlassState title={active ? '没有符合全部条件的影片' : '片库暂无影片'}
            desc={active ? '移除上方条件，或清空后重新筛选' : '添加影片后即可在这里筛选'}
            action={active && <PrimaryCta size="sm" onClick={() => replaceFilters()}>清空条件</PrimaryCta>} />
        )}
        {results.data && (pages > 1 || page > 1) && (
          <nav aria-label="结果分页" className="flex items-center justify-center gap-3 py-3 text-sm">
            <GlassCapsule size="sm" disabled={page <= 1} className="disabled:opacity-40" onClick={() => {
              setHistory(history.slice(0, -1));
              resultsRef.current?.scrollIntoView({ block: 'start' });
            }}>上一页</GlassCapsule>
            <span className="tabular-nums text-[var(--text-dim)]">第 {page} / {pages} 页</span>
            <GlassCapsule size="sm" disabled={page >= pages} className="disabled:opacity-40" onClick={() => {
              if (results.data) setHistory([...history, {
                nextOffset: results.data.nextOffset,
                ids: f.sort === 'random' ? items.map((item) => item.id) : [],
              }]);
              resultsRef.current?.scrollIntoView({ block: 'start' });
            }}>下一页</GlassCapsule>
          </nav>
        )}
      </section>

      <dialog ref={dialog} aria-labelledby="save-group-title" onCancel={(e) => { if (saving) e.preventDefault(); }}
        className="glass-card m-auto w-[min(24rem,92vw)] p-5 text-[var(--text-primary)] backdrop:bg-black/75 backdrop:backdrop-blur-md">
        <form className="space-y-4 text-sm" onSubmit={saveGroup}>
          <div className="flex items-center justify-between">
            <h2 id="save-group-title" className="text-lg font-semibold">保存为分组</h2>
            <GlassCapsule size="sm" aria-label="关闭" disabled={saving} onClick={() => dialog.current?.close()}>
              <X className="size-4" />
            </GlassCapsule>
          </div>
          <input className={INPUT} aria-label="分组名称" placeholder="分组名称" value={name} maxLength={80}
            required disabled={saving} onChange={(e) => setName(e.target.value)} />
          <label className="flex items-center justify-between">
            显示在首页
            <input className={SWITCH} type="checkbox" role="switch"
              checked={pinned && !isPrivate} disabled={isPrivate || saving} onChange={(e) => setPinned(e.target.checked)} />
          </label>
          <label className="flex items-center justify-between">
            <span>设为私密<small className="mt-1 block text-xs text-[var(--text-dim)]">隐藏于首页、搜索和推荐</small></span>
            <input className={SWITCH} type="checkbox" role="switch"
              checked={isPrivate} disabled={saving} onChange={(e) => setPrivate(e.target.checked)} />
          </label>
          {snapshot && (
            <p className="text-xs text-[var(--text-dim)]">
              {total === 0 ? '没有命中影片，请先调整条件' : '此组合仅保存当前命中的影片，新增影片不会自动加入'}
            </p>
          )}
          {(saveError || error) && (
            <p role="alert">{saveError || errorText(error, '请关闭弹窗并重试加载影片')}</p>
          )}
          <div className="flex items-center justify-between gap-3">
            <span aria-live="polite" className="text-[var(--ink)]">{hitLabel}</span>
            <PrimaryCta type="submit" size="sm" className="disabled:opacity-50"
              disabled={saving || !name.trim() || !!error || total === undefined || (snapshot && !total)}>
              {saving ? '保存中…' : '保存'}
            </PrimaryCta>
          </div>
        </form>
      </dialog>
    </div>
  );
};
