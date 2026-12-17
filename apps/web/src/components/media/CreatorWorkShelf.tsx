import React, { useCallback, useMemo, useState } from 'react';
import { ArrowUpRight, Cloud, X } from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  normalizeCoverHint,
  pickCoverVariant,
  type NormalizedCoverHint,
} from '@/components/media/LibraryCoverHint';
import type { CreatorDetailOrder } from '@/api/averaV1';
import type { MediaItem } from '@/types/amane';

type CreatorWorkItem = MediaItem & {
  source_summary?: string;
  latest_source_at?: string;
  first_source_at?: string;
};

export interface CreatorWorkShelfProps {
  works: MediaItem[];
  order?: CreatorDetailOrder;
  onOpen: (id: number) => void;
  onUnlink?: (id: number) => void;
  busy: boolean;
  privacyMasked: boolean;
}

interface IndexTone {
  rail: string;
  accent: string;
  wash: string;
}

const INDEX_TONES: readonly IndexTone[] = [
  {
    rail: 'var(--accent)',
    accent: 'var(--ink)',
    wash: 'linear-gradient(135deg, rgba(var(--accent-rgb), 0.08) 0%, transparent 56%)',
  },
  {
    rail: 'var(--gold)',
    accent: 'var(--gold)',
    wash: 'linear-gradient(135deg, color-mix(in srgb, var(--gold) 8%, transparent) 0%, transparent 56%)',
  },
  {
    rail: 'var(--ink)',
    accent: 'var(--ink)',
    wash: 'linear-gradient(135deg, rgba(var(--ink-rgb), 0.08) 0%, transparent 56%)',
  },
  {
    rail: 'var(--accent-2)',
    accent: 'var(--accent-2)',
    wash: 'linear-gradient(135deg, color-mix(in srgb, var(--accent-2) 9%, transparent) 0%, transparent 56%)',
  },
  {
    rail: 'var(--accent-2)',
    accent: 'var(--gold)',
    wash: 'linear-gradient(135deg, rgba(var(--accent-rgb), 0.07) 0%, transparent 56%)',
  },
  {
    rail: 'var(--stroke-hi)',
    accent: 'var(--text-dim)',
    wash: 'linear-gradient(135deg, rgba(var(--ink-rgb), 0.05) 0%, transparent 56%)',
  },
];

interface PreparedWork {
  work: MediaItem;
  imageCandidates: string[];
  hint: NormalizedCoverHint | null;
  variant: number;
  visualTitle: string;
  indexTitle: string;
  tooltipTitle: string;
  group: string;
  releaseDate: string;
  latestDate: string;
  studio: string;
  detail: string;
  sourceSummary: string;
  cloud: boolean;
  indexMeta: string;
}

type ShelfSegment =
  | { kind: 'visual'; key: string; items: Array<{ prepared: PreparedWork; imageUrl: string }> }
  | { kind: 'index'; key: string; blocks: IndexBlock[] };

interface IndexBlock {
  key: string;
  group: string;
  collapsedGroup: boolean;
  minColPx: number;
  items: PreparedWork[];
}

function cleanText(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  return raw.trim();
}

function cleanMetaValue(raw: unknown): string {
  const value = cleanText(raw);
  if (!value || /^[-—–]+$/.test(value)) return '';
  return value;
}

function formatUtcDate(raw?: unknown): string {
  const trimmed = cleanText(raw);
  if (!trimmed) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) return trimmed;
  const iso =
    /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(trimmed) && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(trimmed)
      ? `${trimmed.replace(' ', 'T')}Z`
      : trimmed;
  const parsed = new Date(iso);
  if (!Number.isNaN(parsed.getTime())) {
    const y = parsed.getFullYear();
    const m = String(parsed.getMonth() + 1).padStart(2, '0');
    const d = String(parsed.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }
  const match = trimmed.match(/^(\d{4}-\d{2}-\d{2})/);
  return match ? match[1] : '';
}

function collectWorkImageUrls(work: MediaItem): string[] {
  const rawCandidates = [work.fanart, work.poster];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const entry of rawCandidates) {
    const trimmed = cleanText(entry);
    if (!trimmed) continue;
    const resolved = transport.resolveMediaUrl(trimmed).trim();
    if (!resolved || seen.has(resolved)) continue;
    seen.add(resolved);
    out.push(resolved);
  }
  return out;
}

function buildMetaLine(
  primaryTitle: string,
  group: string,
  creator: string,
  detail: string,
  releaseDate: string,
  studio: string,
): string {
  const parts: string[] = [];
  const primaryLower = primaryTitle.toLowerCase();
  const groupLower = group.toLowerCase();
  const creatorLower = creator.toLowerCase();

  const pushUnique = (val: string, skipIfInExisting = false) => {
    if (!val) return;
    const lower = val.toLowerCase();
    if (lower === primaryLower || lower === groupLower || lower === creatorLower) return;
    if (parts.some((p) => p.toLowerCase() === lower)) return;
    if (skipIfInExisting && parts.some((p) => p.toLowerCase().includes(lower))) return;
    parts.push(val);
  };

  pushUnique(detail);
  pushUnique(releaseDate, true);
  pushUnique(studio, true);
  return parts.join(' · ');
}

function measureVisualWeight(text: string): number {
  let weight = 0;
  for (const ch of text) {
    const code = ch.codePointAt(0) ?? 0;
    weight += code > 0x2e7f ? 1.85 : 1;
  }
  return weight;
}

function chooseMinColPx(items: PreparedWork[], collapsedGroup: boolean): number {
  if (items.length === 0) return 208;
  const titleWeights: number[] = [];
  const metaWeights: number[] = [];
  for (const item of items) {
    titleWeights.push(measureVisualWeight(item.indexTitle));
    const extraGroupWeight = !collapsedGroup && item.group && item.group !== item.indexTitle
      ? measureVisualWeight(item.group)
      : 0;
    const metaWeight = Math.max(
      measureVisualWeight(item.indexMeta || (item.cloud ? '网盘' : '')),
      measureVisualWeight(item.sourceSummary),
      extraGroupWeight,
    );
    metaWeights.push(metaWeight);
  }
  titleWeights.sort((a, b) => a - b);
  metaWeights.sort((a, b) => a - b);
  const p75Idx = Math.min(items.length - 1, Math.floor(items.length * 0.75));
  const p75Title = titleWeights[p75Idx];
  const p75Meta = metaWeights[p75Idx];

  if (p75Title <= 14 && p75Meta <= 18) return 208;
  if (p75Title <= 26 && p75Meta <= 30) return 264;
  return 320;
}

function buildIndexBlocks(items: PreparedWork[]): IndexBlock[] {
  const rawGroupRuns: Array<{ group: string; items: PreparedWork[] }> = [];
  for (const item of items) {
    const last = rawGroupRuns[rawGroupRuns.length - 1];
    if (last && last.group === item.group) {
      last.items.push(item);
    } else {
      rawGroupRuns.push({ group: item.group, items: [item] });
    }
  }

  const blocks: IndexBlock[] = [];
  let pendingFlat: PreparedWork[] = [];

  const flushFlat = () => {
    if (pendingFlat.length === 0) return;
    const firstId = pendingFlat[0].work.id;
    blocks.push({
      key: `flat-${firstId}-${pendingFlat.length}`,
      group: '',
      collapsedGroup: false,
      minColPx: chooseMinColPx(pendingFlat, false),
      items: pendingFlat,
    });
    pendingFlat = [];
  };

  for (const run of rawGroupRuns) {
    if (run.group && run.items.length >= 2) {
      flushFlat();
      blocks.push({
        key: `group-${run.items[0].work.id}-${run.group}`,
        group: run.group,
        collapsedGroup: true,
        minColPx: chooseMinColPx(run.items, true),
        items: run.items,
      });
    } else {
      pendingFlat.push(...run.items);
    }
  }
  flushFlat();

  return blocks;
}

function handleInteractiveKeyDown(
  e: React.KeyboardEvent<HTMLElement>,
  onActivate: () => void,
) {
  if (e.target !== e.currentTarget) return;
  if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault();
    onActivate();
  }
}

const VisualWorkCard: React.FC<{
  prepared: PreparedWork;
  imageUrl: string;
  order: CreatorDetailOrder;
  onOpen: (id: number) => void;
  onUnlink?: (id: number) => void;
  busy: boolean;
  onImageFail: (url: string) => void;
}> = ({ prepared, imageUrl, order, onOpen, onUnlink, busy, onImageFail }) => {
  const { work, visualTitle, releaseDate, latestDate, studio, detail, sourceSummary, cloud } = prepared;
  const hasFooterPair = Boolean(releaseDate || studio);
  const hasFooterHint = !hasFooterPair && Boolean(detail || cloud);

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onOpen(work.id)}
      onKeyDown={(e) => handleInteractiveKeyDown(e, () => onOpen(work.id))}
      className="group glass-card overflow-hidden cursor-pointer hover:border-[rgba(var(--ink-rgb),0.55)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:border-[rgba(var(--ink-rgb),0.65)] transition-all flex flex-col min-w-0"
    >
      <div className="relative aspect-video bg-[var(--card)] overflow-hidden">
        <img
          key={imageUrl}
          src={imageUrl}
          alt={visualTitle}
          loading="lazy"
          onLoad={(e) => {
            if (e.currentTarget.naturalWidth === 0) onImageFail(imageUrl);
          }}
          onError={() => onImageFail(imageUrl)}
          className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-500"
        />
        {onUnlink ? (
          <button
            type="button"
            title="移出该创作者名下"
            aria-label="移出该创作者名下"
            disabled={busy}
            onClick={(e) => {
              e.stopPropagation();
              onUnlink(work.id);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') e.stopPropagation();
            }}
            className="absolute top-2 right-2 w-8 h-8 sm:w-7 sm:h-7 rounded-full bg-black/65 text-white/85 hover:text-white opacity-100 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] transition-opacity flex items-center justify-center cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        ) : null}
      </div>
      <div className="p-3 space-y-1 min-w-0">
        <div
          className="text-xs font-semibold text-[var(--text-primary)] line-clamp-2 leading-snug break-words"
          title={visualTitle}
        >
          {visualTitle}
        </div>
        {sourceSummary ? (
          <div
            className="text-[11px] text-[var(--ink)]/90 truncate tabular-nums leading-snug"
            title={sourceSummary}
          >
            {sourceSummary}
          </div>
        ) : null}
        {order === 'latest_source' ? (
          <div className="text-[11px] text-[var(--text-dim)] flex items-center justify-between gap-2 tabular-nums min-w-0">
            <span className={latestDate ? 'shrink-0 text-[var(--ink)]' : 'shrink-0 text-[var(--text-faint)]'}>
              {latestDate ? `新到 ${latestDate}` : '新到日期未知'}
            </span>
            {studio ? <span className="truncate">{studio}</span> : null}
          </div>
        ) : order === 'release' ? (
          <div className="text-[11px] text-[var(--text-dim)] flex items-center justify-between gap-2 tabular-nums min-w-0">
            <span className={releaseDate ? 'shrink-0 text-[var(--ink)]' : 'shrink-0 text-[var(--text-faint)]'}>
              {releaseDate || '发行日期未知'}
            </span>
            {studio ? <span className="truncate">{studio}</span> : null}
          </div>
        ) : hasFooterPair ? (
          <div className="text-[11px] text-[var(--text-dim)] flex items-center justify-between gap-2 tabular-nums min-w-0">
            {releaseDate ? <span className="shrink-0">{releaseDate}</span> : null}
            {studio ? <span className="truncate">{studio}</span> : null}
          </div>
        ) : hasFooterHint ? (
          <div className="text-[11px] text-[var(--text-dim)] flex items-center gap-1.5 tabular-nums min-w-0">
            {cloud ? (
              <Cloud className="w-3 h-3 shrink-0 text-[var(--text-faint)]" aria-hidden="true" />
            ) : null}
            <span className="truncate">{detail || '网盘'}</span>
          </div>
        ) : null}
      </div>
    </div>
  );
};

const IndexWorkTile: React.FC<{
  prepared: PreparedWork;
  inGroupFolio: boolean;
  order: CreatorDetailOrder;
  onOpen: (id: number) => void;
  onUnlink?: (id: number) => void;
  busy: boolean;
}> = ({ prepared, inGroupFolio, order, onOpen, onUnlink, busy }) => {
  const { work, variant, indexTitle, tooltipTitle, group, releaseDate, latestDate, sourceSummary, indexMeta, cloud } = prepared;
  const tone = INDEX_TONES[pickCoverVariant(variant)];
  const showInlineGroup = !inGroupFolio && Boolean(group) && group !== indexTitle;
  const orderBadge =
    order === 'latest_source'
      ? (latestDate ? `新到 ${latestDate}` : '新到日期未知')
      : order === 'release'
        ? (releaseDate ? `发行 ${releaseDate}` : '发行日期未知')
        : '';
  const showMetaRow = Boolean(indexMeta || cloud || orderBadge);
  const surfaceStyle: React.CSSProperties = {
    backgroundColor: inGroupFolio
      ? 'color-mix(in srgb, var(--bg-root) 55%, var(--card))'
      : 'var(--card)',
    backgroundImage: tone.wash,
  };

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onOpen(work.id)}
      onKeyDown={(e) => handleInteractiveKeyDown(e, () => onOpen(work.id))}
      style={surfaceStyle}
      className="group relative flex items-center gap-2.5 pl-3.5 pr-2.5 py-2.5 min-h-[50px] rounded-xl border border-[var(--stroke)] hover:border-[rgba(var(--ink-rgb),0.55)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:border-[rgba(var(--ink-rgb),0.65)] transition-all cursor-pointer select-none min-w-0 overflow-hidden"
    >
      <span
        aria-hidden="true"
        className="pointer-events-none absolute left-0 top-2 bottom-2 w-[3px] rounded-r-full opacity-75 group-hover:opacity-100 transition-opacity"
        style={{ background: tone.rail }}
      />
      <div className="flex-1 min-w-0 space-y-0.5">
        {showInlineGroup ? (
          <div
            className="text-[10px] font-medium tracking-wide truncate leading-tight"
            style={{ color: tone.accent }}
            title={group}
          >
            {group}
          </div>
        ) : null}
        <div
          className="text-[13px] font-semibold text-[var(--text-primary)] group-hover:text-[var(--ink)] leading-snug line-clamp-2 break-words tabular-nums transition-colors"
          title={tooltipTitle}
        >
          {indexTitle}
        </div>
        {sourceSummary ? (
          <div
            className="text-[11px] text-[var(--ink)]/90 truncate tabular-nums leading-tight pt-0.5"
            title={sourceSummary}
          >
            {sourceSummary}
          </div>
        ) : null}
        {showMetaRow ? (
          <div
            className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 min-w-0 text-[11px] text-[var(--text-dim)] tabular-nums leading-tight pt-0.5"
            title={[orderBadge, indexMeta || (cloud ? '网盘' : '')].filter(Boolean).join(' · ')}
          >
            {orderBadge ? (
              <span className={orderBadge.endsWith('未知') ? 'text-[var(--text-faint)] shrink-0' : 'text-[var(--ink)] shrink-0'}>
                {orderBadge}
              </span>
            ) : null}
            {cloud ? (
              <Cloud className="w-3 h-3 shrink-0 text-[var(--text-faint)]" aria-hidden="true" />
            ) : null}
            {indexMeta || (!orderBadge && cloud) ? (
              <span className="truncate">{indexMeta || '网盘'}</span>
            ) : null}
          </div>
        ) : null}
      </div>
      {onUnlink ? (
        <button
          type="button"
          title="移出该创作者名下"
          aria-label="移出该创作者名下"
          disabled={busy}
          onClick={(e) => {
            e.stopPropagation();
            onUnlink(work.id);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') e.stopPropagation();
          }}
          className="w-7 h-7 shrink-0 rounded-full flex items-center justify-center text-[var(--text-faint)] hover:text-[var(--text-primary)] hover:bg-[var(--soft)] opacity-90 sm:opacity-35 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] transition-all cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      ) : (
        <ArrowUpRight
          aria-hidden="true"
          className="w-3.5 h-3.5 shrink-0 text-[var(--text-faint)] opacity-45 group-hover:opacity-100 group-hover:text-[var(--ink)] group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-all"
        />
      )}
    </div>
  );
};

export const CreatorWorkShelf: React.FC<CreatorWorkShelfProps> = ({
  works,
  order = 'default',
  onOpen,
  onUnlink,
  busy,
  privacyMasked,
}) => {
  const [failedUrls, setFailedUrls] = useState<ReadonlySet<string>>(() => new Set());

  const markUrlFailed = useCallback((url: string) => {
    setFailedUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  }, []);

  const preparedWorks = useMemo<PreparedWork[]>(() => {
    if (privacyMasked) return [];
    return works.map((work) => {
      const workExt = work as CreatorWorkItem;
      const hint = normalizeCoverHint(work.cover_hint);
      const cleanWorkTitle = cleanMetaValue(work.title);
      const cleanNumber = cleanMetaValue(work.number);
      const group = cleanMetaValue(hint?.group);
      const creator = cleanMetaValue(hint?.creator);
      const hintTitle = cleanMetaValue(hint?.title);
      const sourceSummary = cleanMetaValue(workExt.source_summary);
      const releaseDate = cleanMetaValue(work.release_date) || cleanMetaValue(work.release);
      const detail = cleanMetaValue(hint?.detail).split(' · ').filter(bit =>
        bit !== releaseDate && bit.toLowerCase() !== sourceSummary.toLowerCase()
      ).join(' · ');
      const latestDate = formatUtcDate(workExt.latest_source_at);
      const studio = cleanMetaValue(work.studio);

      const visualTitle = cleanWorkTitle || cleanNumber || hintTitle || group || '未命名作品';
      const indexTitle = hintTitle || cleanWorkTitle || cleanNumber || group || creator || '未命名作品';
      const tooltipTitle = cleanWorkTitle && cleanWorkTitle !== indexTitle ? cleanWorkTitle : indexTitle;
      const variant = hint
        ? hint.variant
        : pickCoverVariant(work.id || indexTitle);
      const indexMeta = buildMetaLine(
        indexTitle,
        group,
        creator,
        detail,
        order === 'default' && releaseDate ? `发行 ${releaseDate}` : '',
        studio,
      );

      return {
        work,
        imageCandidates: collectWorkImageUrls(work),
        hint,
        variant,
        visualTitle,
        indexTitle,
        tooltipTitle,
        group,
        releaseDate,
        latestDate,
        studio,
        detail,
        sourceSummary,
        cloud: Boolean(hint?.cloud),
        indexMeta,
      };
    });
  }, [works, privacyMasked, order]);

  const segments = useMemo<ShelfSegment[]>(() => {
    if (privacyMasked || preparedWorks.length === 0) return [];
    const out: ShelfSegment[] = [];
    let visualBuffer: Array<{ prepared: PreparedWork; imageUrl: string }> = [];
    let indexBuffer: PreparedWork[] = [];

    const flushVisual = () => {
      if (visualBuffer.length === 0) return;
      out.push({
        kind: 'visual',
        key: `visual-${visualBuffer[0].prepared.work.id}-${visualBuffer.length}`,
        items: visualBuffer,
      });
      visualBuffer = [];
    };

    const flushIndex = () => {
      if (indexBuffer.length === 0) return;
      out.push({
        kind: 'index',
        key: `index-${indexBuffer[0].work.id}-${indexBuffer.length}`,
        blocks: buildIndexBlocks(indexBuffer),
      });
      indexBuffer = [];
    };

    for (const prepared of preparedWorks) {
      const liveImage = prepared.imageCandidates.find((url) => !failedUrls.has(url)) || '';
      if (liveImage) {
        flushIndex();
        visualBuffer.push({ prepared, imageUrl: liveImage });
      } else {
        flushVisual();
        indexBuffer.push(prepared);
      }
    }

    flushVisual();
    flushIndex();
    return out;
  }, [preparedWorks, failedUrls, privacyMasked]);

  if (works.length === 0) return null;

  if (privacyMasked) {
    const padWidth = Math.max(2, String(works.length).length);
    return (
      <div
        className="grid gap-2 min-w-0"
        style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 196px), 1fr))' }}
      >
        {works.map((work, idx) => {
          const seq = String(idx + 1).padStart(padWidth, '0');
          return (
            <div
              key={work.id}
              role="button"
              tabIndex={0}
              aria-label={`打开第 ${idx + 1} 项`}
              onClick={() => onOpen(work.id)}
              onKeyDown={(e) => handleInteractiveKeyDown(e, () => onOpen(work.id))}
              className="group relative flex items-center gap-2.5 pl-3.5 pr-2.5 py-2.5 min-h-[48px] rounded-xl border border-[var(--stroke)] bg-[var(--card)] hover:border-[rgba(var(--ink-rgb),0.55)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] transition-all cursor-pointer select-none min-w-0 overflow-hidden"
            >
              <span
                aria-hidden="true"
                className="pointer-events-none absolute left-0 top-2 bottom-2 w-[3px] rounded-r-full bg-[var(--stroke-hi)] opacity-70 group-hover:opacity-100 transition-opacity"
              />
              <span className="font-mono text-[11px] text-[var(--text-faint)] tabular-nums shrink-0">
                {seq}
              </span>
              <div className="flex-1 min-w-0 space-y-1.5" aria-hidden="true">
                <div
                  className="h-2 w-24 max-w-full rounded-full"
                  style={{ backgroundColor: 'color-mix(in srgb, var(--text-dim) 22%, transparent)' }}
                />
                <div
                  className="h-1.5 w-14 max-w-full rounded-full"
                  style={{ backgroundColor: 'color-mix(in srgb, var(--text-faint) 18%, transparent)' }}
                />
              </div>
              {onUnlink ? (
                <button
                  type="button"
                  title="移出作品"
                  aria-label="移出作品"
                  disabled={busy}
                  onClick={(e) => {
                    e.stopPropagation();
                    onUnlink(work.id);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') e.stopPropagation();
                  }}
                  className="w-7 h-7 shrink-0 rounded-full flex items-center justify-center text-[var(--text-faint)] hover:text-[var(--text-primary)] hover:bg-[var(--soft)] opacity-90 sm:opacity-35 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] transition-all cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              ) : (
                <ArrowUpRight
                  aria-hidden="true"
                  className="w-3.5 h-3.5 shrink-0 text-[var(--text-faint)] opacity-45 group-hover:opacity-100 group-hover:text-[var(--ink)] transition-all"
                />
              )}
            </div>
          );
        })}
      </div>
    );
  }

  return (
    <div className="space-y-4 min-w-0">
      {segments.map((segment) => {
        if (segment.kind === 'visual') {
          return (
            <div
              key={segment.key}
              className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 min-w-0"
            >
              {segment.items.map(({ prepared, imageUrl }) => (
                <VisualWorkCard
                  key={prepared.work.id}
                  prepared={prepared}
                  imageUrl={imageUrl}
                  order={order}
                  onOpen={onOpen}
                  onUnlink={onUnlink}
                  busy={busy}
                  onImageFail={markUrlFailed}
                />
              ))}
            </div>
          );
        }

        return (
          <div key={segment.key} className="space-y-3 min-w-0">
            {segment.blocks.map((block) => {
              const gridStyle: React.CSSProperties = {
                gridTemplateColumns: `repeat(auto-fill, minmax(min(100%, ${block.minColPx}px), 1fr))`,
              };

              if (block.collapsedGroup) {
                const sectionTone = INDEX_TONES[pickCoverVariant(block.items[0].variant)];
                return (
                  <section
                    key={block.key}
                    className="glass-card p-3 sm:p-3.5 space-y-2.5 min-w-0"
                  >
                    <div className="flex items-center gap-2 min-w-0 px-0.5">
                      <span
                        aria-hidden="true"
                        className="w-1 h-3.5 rounded-full shrink-0"
                        style={{ background: sectionTone.rail }}
                      />
                      <h3
                        className="text-xs font-semibold tracking-wide text-[var(--text-primary)] truncate"
                        title={block.group}
                      >
                        {block.group}
                      </h3>
                      <span className="text-[11px] text-[var(--text-faint)] tabular-nums shrink-0">
                        {block.items.length} 部
                      </span>
                      <span
                        aria-hidden="true"
                        className="flex-1 h-px bg-[var(--stroke)] min-w-3"
                      />
                    </div>
                    <div className="grid gap-2 min-w-0" style={gridStyle}>
                      {block.items.map((prepared) => (
                        <IndexWorkTile
                          key={prepared.work.id}
                          prepared={prepared}
                          inGroupFolio
                          order={order}
                          onOpen={onOpen}
                          onUnlink={onUnlink}
                          busy={busy}
                        />
                      ))}
                    </div>
                  </section>
                );
              }

              return (
                <div key={block.key} className="grid gap-2 min-w-0" style={gridStyle}>
                  {block.items.map((prepared) => (
                    <IndexWorkTile
                      key={prepared.work.id}
                      prepared={prepared}
                      inGroupFolio={false}
                      order={order}
                      onOpen={onOpen}
                      onUnlink={onUnlink}
                      busy={busy}
                    />
                  ))}
                </div>
              );
            })}
          </div>
        );
      })}
    </div>
  );
};
