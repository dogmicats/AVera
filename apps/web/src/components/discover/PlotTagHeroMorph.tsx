import React, { useLayoutEffect, useRef, useState } from 'react';
import { ArrowLeft, Play, RefreshCw, Sparkles } from 'lucide-react';
import { formatMs } from '@/adapters/player';
import type { PlotTagSort } from '@/api/client';
import { SceneArt, collectPlotTagArt } from '@/components/media/SceneArt';
import { GlassCapsule } from '@/components/ui/GlassKit';
import type { PlotTagItem, PlotTagSceneItem } from '@/types/amane';

export const PLOT_SORT_OPTIONS: Array<{ key: PlotTagSort; label: string }> = [
  { key: 'discover', label: '惊喜发现' },
  { key: 'fresh', label: '最近上新' },
  { key: 'hidden', label: '小众宝藏' },
  { key: 'random', label: '手气混排' },
  { key: 'popular', label: '作品最多' },
];

export function nextPlotSeed(prev: number): number {
  const raw = Math.floor((Date.now() % 999983) + Math.random() * 997) + 1;
  return raw === prev ? raw + 1 : raw;
}

export interface PlotHeroOrigin {
  tagId: number;
  name: string;
  count: number;
  cover: string;
  covers: string[];
  hookQuote: string;
  pinMid: number;
  pinChapter: number;
  rect?: { left: number; top: number; width: number; height: number };
  fromPath?: string;
  fromLabel?: string;
}

export function capturePlotCardOrigin(
  el: HTMLElement | null,
  tag: PlotTagItem,
  extra?: { fromPath?: string; fromLabel?: string },
): PlotHeroOrigin {
  const r = el?.getBoundingClientRect();
  const covers = collectPlotTagArt(tag);
  return {
    tagId: tag.id,
    name: tag.name,
    count: Number(tag.count || 0),
    cover: covers[0] || tag.cover || '',
    covers,
    hookQuote: tag.hook_quote || '',
    pinMid: Number(tag.featured_mid || tag.sample_mid || 0),
    pinChapter: Number(tag.featured_chapter_idx || 0),
    rect: r && r.width > 20 && r.height > 20
      ? { left: r.left, top: r.top, width: r.width, height: r.height }
      : undefined,
    fromPath: extra?.fromPath,
    fromLabel: extra?.fromLabel,
  };
}

export function buildPlotTagUrl(tag: PlotTagItem): string {
  const sp = new URLSearchParams({ tab: 'plot', tag: String(tag.id) });
  const pinMid = Number(tag.featured_mid || tag.sample_mid || 0);
  const pinChapter = Number(tag.featured_chapter_idx || 0);
  if (pinMid > 0) sp.set('pin', String(pinMid));
  if (pinChapter > 0) sp.set('chidx', String(pinChapter));
  return `/discover?${sp.toString()}`;
}

export const PlotSortCapsulesBar: React.FC<{
  sort: PlotTagSort;
  onSelectSort: (next: PlotTagSort) => void;
  onShuffle: () => void;
  onRandomOpen?: () => void;
  fetching?: boolean;
  canRandomOpen?: boolean;
}> = ({ sort, onSelectSort, onShuffle, onRandomOpen, fetching = false, canRandomOpen = false }) => (
  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] pb-2">
    <div className="flex flex-wrap items-center gap-5" role="group" aria-label="剧情桥段排序方式">
      {PLOT_SORT_OPTIONS.map((opt) => {
        const active = sort === opt.key;
        return (
          <button
            key={opt.key}
            type="button"
            aria-pressed={active}
            onClick={() => onSelectSort(opt.key)}
            className={`relative pb-1.5 text-xs sm:text-[13px] cursor-pointer transition-colors ${
              active ? 'text-white font-semibold' : 'text-[var(--text-dim)] hover:text-white/90'
            }`}
          >
            {opt.label}
            {active ? (
              <span className="absolute inset-x-0 -bottom-[9px] h-[2px] rounded-full bg-[var(--ink)]" />
            ) : null}
          </button>
        );
      })}
    </div>
    <div className="flex items-center gap-4 text-xs">
      <button
        type="button"
        disabled={fetching}
        title="换一批新的剧情桥段组合与封面剧照"
        onClick={onShuffle}
        className="inline-flex items-center gap-1.5 text-[var(--text-dim)] hover:text-white disabled:opacity-50 cursor-pointer transition-colors"
      >
        <RefreshCw className={`w-3.5 h-3.5 ${fetching ? 'animate-spin' : ''}`} />
        换一批
      </button>
      {canRandomOpen && onRandomOpen ? (
        <button
          type="button"
          title="随机打开一个剧情桥段直接看片"
          onClick={onRandomOpen}
          className="inline-flex items-center gap-1 text-[var(--gold)] hover:brightness-115 cursor-pointer transition-colors"
        >
          <Sparkles className="w-3.5 h-3.5" />
          随便逛一个
        </button>
      ) : null}
    </div>
  </div>
);

export const PlotTagDetailHero: React.FC<{
  tagId: number;
  name: string;
  count?: number;
  hookQuote?: string;
  covers: string[];
  origin?: PlotHeroOrigin | null;
  spotlightScene?: PlotTagSceneItem;
  backLabel?: string;
  onBack: () => void;
  onJumpSpotlight?: (scene: PlotTagSceneItem) => void;
}> = ({
  tagId,
  name,
  count,
  hookQuote,
  covers,
  origin,
  spotlightScene,
  backLabel = '全部桥段',
  onBack,
  onJumpSpotlight,
}) => {
  const heroRef = useRef<HTMLDivElement | null>(null);
  const [exiting, setExiting] = useState(false);

  // FLIP shared-element morph ("一镜到底"): start at the clicked card's exact viewport rect
  // and glide smoothly on GPU compositor into the full cinematic hero banner.
  useLayoutEffect(() => {
    const el = heroRef.current;
    const rect = origin && origin.tagId === tagId ? origin.rect : undefined;
    if (!el || !rect) return;
    const reduced =
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (reduced) return;

    const target = el.getBoundingClientRect();
    if (target.width <= 0 || target.height <= 0) return;

    const dx = rect.left - target.left;
    const dy = rect.top - target.top;
    const sx = Math.max(0.18, Math.min(1.5, rect.width / target.width));
    const sy = Math.max(0.18, Math.min(1.5, rect.height / target.height));

    el.style.willChange = 'transform, border-radius';
    el.style.transformOrigin = 'top left';
    el.style.transition = 'none';
    el.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(${sx}, ${sy})`;
    el.style.borderRadius = '16px';

    // Commit initial frame before transitioning into final layout
    void el.getBoundingClientRect();

    const raf = window.requestAnimationFrame(() => {
      el.style.transition =
        'transform 420ms cubic-bezier(0.22, 1, 0.36, 1), border-radius 420ms cubic-bezier(0.22, 1, 0.36, 1)';
      el.style.transform = 'translate3d(0, 0, 0) scale(1, 1)';
      el.style.borderRadius = '24px';
    });

    const cleanup = window.setTimeout(() => {
      el.style.willChange = '';
      el.style.transition = '';
      el.style.transform = '';
      el.style.transformOrigin = '';
    }, 460);

    return () => {
      window.cancelAnimationFrame(raf);
      window.clearTimeout(cleanup);
    };
  }, [tagId, origin]);

  const handleBackClick = () => {
    const reduced =
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (reduced || exiting) {
      onBack();
      return;
    }
    setExiting(true);
    window.setTimeout(() => {
      onBack();
    }, 150);
  };

  const heroSources = covers.length > 0
    ? covers
    : [spotlightScene?.thumb, spotlightScene?.fanart].filter((u): u is string => Boolean(u));

  return (
    <div
      ref={heroRef}
      data-testid="plot-tag-hero"
      className={`relative overflow-hidden rounded-3xl border border-[var(--stroke)] bg-[var(--card)] h-[210px] sm:h-[250px] lg:h-[286px] shadow-2xl transition-all duration-150 ${
        exiting ? 'opacity-0 scale-[0.97]' : 'opacity-100 scale-100'
      }`}
    >
      <SceneArt
        sources={heroSources}
        alt={name}
        label={name}
        variant="plot"
        imgClassName="object-[50%_22%]"
      />
      <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-black/92 via-black/48 to-black/25" />
      <div className="pointer-events-none absolute inset-0 bg-gradient-to-r from-black/65 via-transparent to-transparent" />

      {/* 顶部返回与影片计数 */}
      <div className="absolute top-3.5 inset-x-4 z-10 flex items-center justify-between gap-3">
        <GlassCapsule size="sm" onClick={handleBackClick}>
          <ArrowLeft className="w-3.5 h-3.5" />
          {backLabel}
        </GlassCapsule>
        {typeof count === 'number' && count > 0 ? (
          <span className="px-3 py-1 rounded-full bg-black/55 backdrop-blur-md border border-white/15 text-xs font-semibold text-[var(--ink)] tabular-nums">
            {count} 部影片
          </span>
        ) : null}
      </div>

      {/* 底部标签名、封面同款台词与直达按钮 */}
      <div className="absolute bottom-4 inset-x-4 sm:inset-x-6 z-10 flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div className="space-y-1.5 min-w-0">
          <div className="flex items-center gap-2">
            <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] text-[10px] font-semibold text-[var(--ink)]">
              剧情桥段
            </span>
            {spotlightScene?.number ? (
              <span className="text-[11px] font-mono text-white/75 truncate">
                封面出处 · {spotlightScene.number}
              </span>
            ) : null}
          </div>
          <h2 className="text-2xl sm:text-3xl font-bold text-white tracking-tight truncate pill-shadow-text">
            # {name}
          </h2>
          {hookQuote ? (
            <p className="text-xs sm:text-sm text-[var(--gold)] line-clamp-2 max-w-2xl pill-shadow-text">
              「{hookQuote}」
            </p>
          ) : null}
        </div>

        {spotlightScene && onJumpSpotlight ? (
          <button
            type="button"
            onClick={() => onJumpSpotlight(spotlightScene)}
            className="shrink-0 inline-flex items-center gap-2 px-4 py-2 rounded-full bg-[var(--accent)] text-[var(--on-accent)] text-xs font-bold shadow-lg hover:brightness-110 active:scale-[0.98] transition-all cursor-pointer"
          >
            <Play className="w-3.5 h-3.5 fill-current" />
            空降封面这一幕 · {formatMs(spotlightScene.start_ms)}
          </button>
        ) : null}
      </div>
    </div>
  );
};
