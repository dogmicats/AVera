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
