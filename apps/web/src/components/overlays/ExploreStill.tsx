import React, { useEffect, useId, useLayoutEffect, useMemo, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowUpRight, ChevronDown, ChevronUp, Compass, Sparkles } from 'lucide-react';
import { transport } from '@/adapters/transport';

export interface FromStillItem {
  item_id: number;
  number: string;
  title: string;
  url: string;
  caption: string;
}

export interface FromStillGroup {
  key: string;
  label: string;
  reason: string;
  items: FromStillItem[];
}

export interface FromStillGalleryTerm {
  id: string;
  name: string;
  group?: string;
}

export interface FromStillResponse {
  origin?: string;
  elements?: string[];
  gallery_terms?: FromStillGalleryTerm[];
  groups: FromStillGroup[];
}

export interface ExploreStillSelectPayload {
  itemId: number;
  groupKey: string;
  scrollLeft: number;
}

export interface ExploreStillProps {
  itemId: number;
  stillIndex: number;
  originalUrl: string;
  scope: string;
  enabled: boolean;
  hidden?: boolean;
  initialGalleryTerms?: FromStillGalleryTerm[];
  expanded: boolean;
  selectedGroupKey: string | null;
  restoreScrollLeft: number | null;
  onExpandedChange: (expanded: boolean) => void;
  onGroupKeyChange: (groupKey: string) => void;
  onScrollRestored: () => void;
  onSelectItem: (payload: ExploreStillSelectPayload) => void;
  onNavigateGallery?: (termIds: string[]) => void;
}

function normalizeStillOrigin(raw?: string): string {
  const s = String(raw || '').trim();
  if (!s) return '';
  const withoutHost = s.replace(/^https?:\/\/[^/]+/i, '');
  const withoutSig = withoutHost
    .replace(/([?&])exp=\d+&sig=[^&]*/gi, '$1')
    .replace(/[?&]+$/, '')
    .replace(/\?&/, '?');
  return withoutSig;
}

function extractPathParam(raw?: string): string {
  const s = String(raw || '');
  const qIdx = s.indexOf('?');
  if (qIdx < 0) return '';
  try {
    const sp = new URLSearchParams(s.slice(qIdx + 1));
    return (sp.get('p') || sp.get('path') || '').trim();
  } catch {
    return '';
  }
}

function sanitizeGalleryTerms(list?: readonly FromStillGalleryTerm[]): FromStillGalleryTerm[] {
  if (!Array.isArray(list)) return [];
  const seen = new Set<string>();
  const out: FromStillGalleryTerm[] = [];
  for (const raw of list) {
    const id = String(raw?.id || '').trim();
    const name = String(raw?.name || '').trim();
    if (!id || !name || seen.has(id)) continue;
    seen.add(id);
    out.push({ id, name, group: String(raw?.group || '').trim() });
    if (out.length >= 4) break;
  }
  return out;
}

export const ExploreStill: React.FC<ExploreStillProps> = ({
  itemId,
  stillIndex,
  originalUrl,
  scope,
  enabled,
  hidden = false,
  initialGalleryTerms,
  expanded,
  selectedGroupKey,
  restoreScrollLeft,
  onExpandedChange,
  onGroupKeyChange,
  onScrollRestored,
  onSelectItem,
  onNavigateGallery,
}) => {
  const baseId = useId();
  const triggerBtnRef = useRef<HTMLButtonElement>(null);
  const stripRef = useRef<HTMLDivElement>(null);
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const cardRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const resolvedIndex = Number.isInteger(stillIndex) && stillIndex >= 0 ? stillIndex : -1;
  const stillIdentity = `${scope}:${itemId}:${resolvedIndex}:${normalizeStillOrigin(originalUrl)}`;
  const prevStateRef = useRef({ expanded, stillIdentity });

  const canQuery =
    enabled &&
    Boolean(scope) &&
    Number.isInteger(itemId) &&
    itemId > 0;

  const normalizedOrigin = normalizeStillOrigin(originalUrl);
  const originPathParam = extractPathParam(originalUrl);
  const { data, isError, isPending, isFetching } = useQuery<FromStillResponse>({
    queryKey: ['from-still', scope, itemId, resolvedIndex, normalizedOrigin],
    queryFn: ({ signal }) =>
      transport.request<FromStillResponse>(
        `/api/v1/discovery/from-still/${itemId}/${resolvedIndex}?u=${encodeURIComponent(originalUrl)}`,
        { signal },
      ),
    enabled: canQuery,
    staleTime: 30_000,
    gcTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
  });

  const originMatched = useMemo(() => {
    if (!canQuery || isError || !data) return false;
    if (!data.origin) return resolvedIndex >= 0;
    const dataNorm = normalizeStillOrigin(data.origin);
    if (normalizedOrigin && dataNorm && dataNorm === normalizedOrigin) return true;
    const dataPath = extractPathParam(data.origin);
    if (originPathParam && dataPath && dataPath === originPathParam) return true;
    return resolvedIndex >= 0;
  }, [canQuery, isError, data, normalizedOrigin, originPathParam, resolvedIndex]);

  const groups = useMemo<FromStillGroup[]>(() => {
    if (!originMatched || !Array.isArray(data?.groups)) return [];
    return data.groups.filter(
      (g) => Boolean(g && g.key && g.label && Array.isArray(g.items) && g.items.length > 0),
    );
  }, [originMatched, data]);

  const galleryTerms = useMemo<FromStillGalleryTerm[]>(() => {
    const immediate = sanitizeGalleryTerms(initialGalleryTerms);
    const hasServerTerms =
      canQuery &&
      !isError &&
      Array.isArray(data?.gallery_terms) &&
      data.gallery_terms.length > 0 &&
      (originMatched || resolvedIndex >= 0);
    if (hasServerTerms) {
      return sanitizeGalleryTerms([...(data?.gallery_terms ?? []), ...immediate]);
    }
    return immediate;
  }, [initialGalleryTerms, canQuery, isError, data, originMatched, resolvedIndex]);

  const activeIndex = useMemo(() => {
    if (groups.length === 0) return -1;
    if (selectedGroupKey) {
      const idx = groups.findIndex((g) => g.key === selectedGroupKey);
      if (idx >= 0) return idx;
    }
    return 0;
  }, [groups, selectedGroupKey]);

  const activeGroup = activeIndex >= 0 ? groups[activeIndex] : null;

  useEffect(() => {
    if (expanded && !isPending && !isFetching && groups.length === 0) {
      onExpandedChange(false);
    }
  }, [expanded, isPending, isFetching, groups.length, onExpandedChange]);

  useEffect(() => {
    const prev = prevStateRef.current;
    prevStateRef.current = { expanded, stillIdentity };
    if (prev.stillIdentity === stillIdentity && prev.expanded && !expanded && groups.length > 0) {
      triggerBtnRef.current?.focus();
    }
  }, [expanded, stillIdentity, groups.length]);

  useLayoutEffect(() => {
    if (!expanded || activeIndex < 0) return;
    const tab = tabRefs.current[activeIndex];
    const strip = tab?.parentElement;
    if (!tab || !strip) return;
    const revealSelected = () => {
      const a = tab.getBoundingClientRect();
      const b = strip.getBoundingClientRect();
      if (a.left < b.left || a.right > b.right) {
        strip.scrollLeft += a.left - b.left - (b.width - a.width) / 2;
      }
    };
    revealSelected();
    if (typeof ResizeObserver === 'undefined') return;
    const resize = new ResizeObserver(revealSelected);
    resize.observe(strip);
    resize.observe(tab);
    return () => resize.disconnect();
  }, [expanded, activeIndex, stillIdentity]);

  useLayoutEffect(() => {
    if (!expanded || !activeGroup || restoreScrollLeft === null) return;
    const el = stripRef.current;
    if (!el) return;
    if (!selectedGroupKey || activeGroup.key === selectedGroupKey) {
      el.scrollLeft = Math.max(0, restoreScrollLeft);
    }
    onScrollRestored();
  }, [expanded, activeGroup, restoreScrollLeft, selectedGroupKey, onScrollRestored]);

  if (hidden || !enabled || (!activeGroup && galleryTerms.length === 0)) return null;
  const elements = Array.isArray(data?.elements) ? data.elements.filter(Boolean).slice(0, 4) : [];

  const panelId = `${baseId}-panel`;
  const tabPanelId = `${baseId}-tabpanel`;
  const activeTabId = `${baseId}-tab-${activeIndex}`;

  const selectGroupByIndex = (nextIdx: number, focusTab = false) => {
    const target = groups[nextIdx];
    if (!target) return;
    onGroupKeyChange(target.key);
    if (stripRef.current) {
      stripRef.current.scrollLeft = 0;
    }
    if (focusTab) {
      tabRefs.current[nextIdx]?.focus();
    }
  };

  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, idx: number) => {
    let nextIdx: number | null = null;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % groups.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + groups.length) % groups.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = groups.length - 1;
    if (nextIdx !== null) {
      e.preventDefault();
      e.stopPropagation();
      if (groups.length > 1) {
        selectGroupByIndex(nextIdx, true);
      }
    }
  };

  const handleCardKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, idx: number) => {
    if (!activeGroup) return;
    const count = activeGroup.items.length;
    let nextIdx: number | null = null;
    if (e.key === 'ArrowRight') nextIdx = Math.min(count - 1, idx + 1);
    else if (e.key === 'ArrowLeft') nextIdx = Math.max(0, idx - 1);
    if (nextIdx !== null) {
      e.preventDefault();
      e.stopPropagation();
      if (count > 1) {
        cardRefs.current[nextIdx]?.focus();
      }
    }
  };

  if (!expanded || !activeGroup) {
    return (
      <div
        className="w-full min-w-0 flex justify-center z-30 pt-1"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="max-w-full inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full border border-white/20 bg-[#120e18]/80 shadow-xl backdrop-blur-xl overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {galleryTerms.length > 0 && onNavigateGallery ? (
            <>
              <span className="shrink-0 inline-flex items-center gap-1 pr-1 text-[11px] font-medium text-white/60 whitespace-nowrap">
                <Sparkles className="w-3 h-3 text-[var(--ink)] shrink-0" aria-hidden="true" />
                <span>画面元素</span>
              </span>
              {galleryTerms.map((term) => (
                <button
                  key={term.id}
                  type="button"
                  onClick={() => onNavigateGallery([term.id])}
                  title={`去视觉画廊找「${term.name}」`}
                  className="shrink-0 inline-flex items-center px-2.5 py-1 rounded-full bg-white/[0.11] hover:bg-white/[0.2] border border-white/[0.14] text-xs font-medium text-white transition-colors cursor-pointer whitespace-nowrap"
                >
                  {term.name}
                </button>
              ))}
              {galleryTerms.length >= 2 ? (
                <button
                  type="button"
                  onClick={() => onNavigateGallery(galleryTerms.slice(0, 3).map((t) => t.id))}
                  title={`去视觉画廊组合查找：${galleryTerms.slice(0, 3).map((t) => t.name).join(' 与 ')}`}
                  className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-[rgba(var(--accent-rgb),0.26)] hover:bg-[rgba(var(--accent-rgb),0.38)] border border-[rgba(var(--ink-rgb),0.45)] text-xs font-semibold text-[var(--ink)] transition-colors cursor-pointer whitespace-nowrap"
                >
                  <span>以此组合找</span>
                  <ArrowUpRight className="w-3 h-3 shrink-0" aria-hidden="true" />
                </button>
              ) : null}
            </>
          ) : null}

          {activeGroup ? (
            <>
              {galleryTerms.length > 0 && onNavigateGallery ? (
                <span className="h-3.5 w-px bg-white/20 shrink-0 mx-0.5" aria-hidden="true" />
              ) : null}
              <button
                ref={triggerBtnRef}
                type="button"
                aria-expanded={false}
                aria-controls={panelId}
                onClick={() => onExpandedChange(true)}
                className="shrink-0 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs text-[var(--ink)] hover:bg-white/[0.1] transition-colors cursor-pointer whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
              >
                <Compass className="w-3.5 h-3.5 shrink-0 text-[var(--ink)]" aria-hidden="true" />
                <span className="font-medium shrink-0">沿这张找</span>
                {galleryTerms.length === 0 ? (
                  <span className="text-[var(--text-dim)] max-w-[180px] truncate">
                    {elements.length ? elements.join(' · ') : activeGroup.label}
                  </span>
                ) : null}
                <ChevronUp className="w-3.5 h-3.5 shrink-0 text-[var(--text-dim)]" aria-hidden="true" />
              </button>
            </>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <section
      id={panelId}
      aria-label="沿这张找"
      className="w-full max-w-4xl mx-auto min-w-0 z-30 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] px-3 py-2.5 sm:px-4 sm:py-3 overflow-hidden"
      onClick={(e) => e.stopPropagation()}
    >
      {elements.length > 0 && (
        <p className="pb-2 text-xs text-[var(--text-dim)] truncate" title={elements.join(' · ')}>
          这张画面里有 <span className="text-[var(--ink)]">{elements.join(' · ')}</span>
        </p>
      )}
      {/* 条件切换与回原图 */}
      <div className="flex items-center justify-between gap-2 min-w-0">
        <div
          role="tablist"
          aria-label="沿这张找条件"
          className="flex items-center gap-1.5 min-w-0 flex-1 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {groups.map((group, idx) => {
            const isSelected = idx === activeIndex;
            return (
              <button
                key={group.key}
                ref={(el) => {
                  tabRefs.current[idx] = el;
                }}
                id={`${baseId}-tab-${idx}`}
                type="button"
                role="tab"
                aria-selected={isSelected}
                aria-controls={tabPanelId}
                tabIndex={isSelected ? 0 : -1}
                onClick={() => selectGroupByIndex(idx)}
                onKeyDown={(e) => handleTabKeyDown(e, idx)}
                className={[
                  'inline-flex items-center gap-1.5 min-h-8 px-3 py-1 rounded-full border text-xs whitespace-nowrap shrink-0 transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]',
                  isSelected
                    ? 'border-[var(--ink)] text-[var(--ink)] font-semibold'
                    : 'border-[var(--stroke)] text-[var(--text-dim)] hover:text-[var(--ink)] hover:border-[var(--ink)]',
                ].join(' ')}
              >
                {isSelected ? (
                  <span
                    className="w-1.5 h-1.5 rounded-full bg-[var(--ink)] shrink-0"
                    aria-hidden="true"
                  />
                ) : null}
                <span>{group.label}</span>
              </button>
            );
          })}
        </div>

        <button
          type="button"
          aria-expanded={true}
          aria-controls={panelId}
          onClick={() => onExpandedChange(false)}
          aria-label="收起并返回原图"
          className="inline-flex items-center gap-1 min-h-8 px-2.5 py-1 rounded-full border border-[var(--stroke)] text-xs text-[var(--text-dim)] hover:text-[var(--ink)] hover:border-[var(--ink)] shrink-0 transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
        >
          <ChevronDown className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          <span>回原图</span>
        </button>
      </div>

      {/* 本组依据 */}
      {activeGroup.reason ? (
        <p
          className="mt-1.5 text-[11px] leading-snug text-[var(--text-dim)] truncate"
          title={activeGroup.reason}
        >
          {activeGroup.reason}
        </p>
      ) : null}

      {/* 单层紧凑比图条 */}
      <div
        ref={stripRef}
        id={tabPanelId}
        role="tabpanel"
        aria-labelledby={activeTabId}
        className="mt-2 flex items-stretch gap-2.5 min-w-0 overflow-x-auto pb-0.5 snap-x snap-mandatory"
      >
        {activeGroup.items.map((item, idx) => {
          const heading = [item.number, item.title].filter(Boolean).join(' · ') || `#${item.item_id}`;
          const ariaLabel = item.caption ? `查看 ${heading} 详情，${item.caption}` : `查看 ${heading} 详情`;
          return (
            <button
              key={`${activeGroup.key}-${item.item_id}-${idx}`}
              ref={(el) => {
                cardRefs.current[idx] = el;
              }}
              type="button"
              aria-label={ariaLabel}
              onClick={() =>
                onSelectItem({
                  itemId: item.item_id,
                  groupKey: activeGroup.key,
                  scrollLeft: stripRef.current?.scrollLeft ?? 0,
                })
              }
              onKeyDown={(e) => handleCardKeyDown(e, idx)}
              className="group w-36 sm:w-44 shrink-0 snap-start rounded-xl border border-[var(--stroke)] bg-[var(--card)] p-1.5 text-left transition-colors hover:border-[var(--ink)] cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ink)]"
            >
              <div className="w-full aspect-video rounded-lg overflow-hidden border border-[var(--stroke)] bg-[var(--card)]">
                <img
                  src={transport.resolveMediaUrl(item.url)}
                  alt={heading}
                  loading="lazy"
                  decoding="async"
                  className="w-full h-full object-cover transition-transform duration-200 group-hover:scale-105"
                />
              </div>
              <div className="mt-1.5 px-0.5 min-w-0">
                <div className="text-xs font-medium text-[var(--ink)] truncate" title={heading}>
                  {heading}
                </div>
                {item.caption ? (
                  <div
                    className="mt-0.5 text-[11px] text-[var(--text-dim)] truncate"
                    title={item.caption}
                  >
                    {item.caption}
                  </div>
                ) : null}
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
};
