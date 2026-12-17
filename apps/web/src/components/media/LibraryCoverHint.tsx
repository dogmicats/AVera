import React from 'react';
import { Cloud } from 'lucide-react';

import type { MediaItem } from '@/types/amane';

export type NormalizedCoverHint = NonNullable<MediaItem['cover_hint']>;

interface CoverTone {
  surface: React.CSSProperties;
  accent: string;
  rule: string;
  frame?: string;
  motif: 'bar' | 'frame' | 'corner' | 'rule';
}

const COVER_TONES: readonly CoverTone[] = [
  {
    surface: { backgroundColor: 'var(--card)', backgroundImage: 'radial-gradient(circle at 86% 18%, rgba(var(--accent-rgb), 0.28), transparent 58%), linear-gradient(155deg, var(--soft) 0%, var(--card) 56%, var(--bg-root) 100%)' },
    accent: 'var(--ink)', rule: 'var(--accent)', motif: 'bar',
  },
  {
    surface: { backgroundColor: 'var(--card)', backgroundImage: 'radial-gradient(circle at 18% 82%, color-mix(in srgb, var(--gold) 22%, transparent), transparent 60%), linear-gradient(150deg, color-mix(in srgb, var(--gold) 14%, var(--card)) 0%, var(--card) 54%, var(--bg-root) 100%)' },
    accent: 'var(--gold)', rule: 'var(--gold)', frame: 'color-mix(in srgb, var(--gold) 24%, var(--stroke))', motif: 'frame',
  },
  {
    surface: { backgroundColor: 'var(--bg-root)', backgroundImage: 'radial-gradient(circle at 85% 84%, rgba(var(--ink-rgb), 0.22), transparent 58%), linear-gradient(135deg, var(--bg-root) 0%, var(--card) 60%, var(--soft) 100%)' },
    accent: 'var(--ink)', rule: 'var(--ink)', motif: 'corner',
  },
  {
    surface: { backgroundColor: 'var(--card)', backgroundImage: 'radial-gradient(circle at 20% 18%, color-mix(in srgb, var(--accent-2) 24%, transparent), transparent 56%), linear-gradient(168deg, var(--soft) 0%, var(--card) 52%, var(--bg-root) 100%)' },
    accent: 'var(--accent-2)', rule: 'var(--accent-2)', motif: 'rule',
  },
  {
    surface: { backgroundColor: 'var(--bg-root)', backgroundImage: 'radial-gradient(circle at 14% 20%, rgba(var(--accent-rgb), 0.24), transparent 54%), radial-gradient(circle at 88% 78%, color-mix(in srgb, var(--gold) 18%, transparent), transparent 54%), linear-gradient(180deg, var(--card) 0%, var(--bg-root) 100%)' },
    accent: 'var(--gold)', rule: 'var(--accent-2)', motif: 'bar',
  },
  {
    surface: { backgroundColor: 'var(--bg-root)', backgroundImage: 'radial-gradient(circle at 50% 0%, rgba(var(--ink-rgb), 0.14), transparent 54%), linear-gradient(180deg, var(--card) 0%, var(--bg-root) 82%)' },
    accent: 'var(--text-dim)', rule: 'var(--stroke-hi)', frame: 'var(--stroke-hi)', motif: 'frame',
  },
];

export function pickCoverVariant(seed: string | number): number {
  if (typeof seed === 'number' && Number.isFinite(seed)) return ((Math.trunc(seed) % 6) + 6) % 6;
  let hash = 0;
  for (const ch of String(seed || '')) hash = ((hash * 31) + ch.charCodeAt(0)) | 0;
  return ((hash % 6) + 6) % 6;
}

export const getLibraryCoverSurface = (variant: number): React.CSSProperties => COVER_TONES[pickCoverVariant(variant)].surface;

export function normalizeCoverHint(raw: unknown, separateMeasurements = false): NormalizedCoverHint | null {
  if (!raw || typeof raw !== 'object') return null;
  const o = raw as Partial<NormalizedCoverHint> & { caption?: unknown };
  const clean = (v: unknown) => (typeof v === 'string' ? v.trim() : '');
  const creator = clean(o.creator), title = clean(o.title), group = clean(o.group), detail = clean(
    separateMeasurements && typeof o.caption === 'string' ? o.caption : o.detail,
  );
  if (!creator && !title && !group && !detail) return null;
  const variant = typeof o.variant === 'number' && Number.isFinite(o.variant)
    ? pickCoverVariant(o.variant)
    : pickCoverVariant(`${creator}|${title}|${group}|${detail}`);
  return { creator, title, group, detail, variant, cloud: Boolean(o.cloud) };
}

interface LibraryCoverHintProps {
  hint: NormalizedCoverHint;
  layout?: 'poster' | 'landscape' | 'compact' | 'creator';
  safeOverlay?: boolean;
  badge?: string;
}

export const LibraryCoverHint: React.FC<LibraryCoverHintProps> = ({
  hint, layout = 'poster', safeOverlay = true, badge,
}) => {
  const tone = COVER_TONES[pickCoverVariant(hint.variant)];
  const frameEl = tone.motif === 'frame' ? (
    <div className="pointer-events-none absolute inset-2 rounded-[calc(var(--r-img)-4px)] border" style={{ borderColor: tone.frame || 'var(--stroke)' }} />
  ) : tone.motif === 'corner' ? (
    <div className={`pointer-events-none absolute right-2.5 w-3.5 h-3.5 border-b border-r opacity-50 ${safeOverlay && layout !== 'creator' ? 'bottom-8' : 'bottom-2.5'}`} style={{ borderColor: tone.rule }} />
  ) : null;

  if (layout === 'creator') {
    const name = hint.title || hint.creator;
    return (
      <div className="relative w-full h-full overflow-hidden select-none text-left flex flex-col justify-center gap-2 px-5 pt-8 pb-4" style={tone.surface}>
        {frameEl}
        {badge ? (
          <span className="absolute top-3.5 right-4 text-[10px] text-[var(--text-dim)]" title={badge}>{badge}</span>
        ) : null}
        <span className="w-7 h-0.5 rounded-full opacity-90" style={{ background: tone.rule }} />
        <div className="text-lg font-bold text-[var(--text-primary)] leading-tight line-clamp-2 break-words" title={name}>{name}</div>
        {hint.detail ? (
          <div className="text-xs text-[var(--text-dim)] leading-relaxed line-clamp-3 break-words" title={hint.detail}>
            {hint.detail}
          </div>
        ) : null}
      </div>
    );
  }

  const headline = hint.title || hint.creator || hint.group || hint.detail;
  const eyebrow = hint.title ? (hint.creator || (hint.group !== headline ? hint.group : '')) : (hint.group && hint.group !== headline ? hint.group : '');
  const meta = [
    hint.group && hint.group !== headline && hint.group !== eyebrow ? hint.group : '',
    hint.detail && hint.detail !== headline && hint.detail !== eyebrow ? hint.detail : '',
  ].filter(Boolean).join(' · ');
  const padClass = !safeOverlay ? 'px-3.5 py-3 pr-9' : layout === 'compact' ? 'px-2.5 pt-8 pb-8' : layout === 'landscape' ? 'px-3.5 pt-8 pb-8' : 'px-3.5 pt-10 pb-10';
  const headlineClass = layout === 'compact' ? 'text-[12px] line-clamp-2' : layout === 'landscape' ? 'text-[13px] line-clamp-2' : 'text-[13px] line-clamp-3';

  return (
    <div className={`relative w-full h-full overflow-hidden select-none text-left flex flex-col justify-center ${padClass}`} style={tone.surface}>
      {frameEl}
      <div className={`relative z-10 min-w-0 space-y-1.5 ${tone.motif === 'bar' ? 'pl-2.5 border-l-2' : ''}`} style={tone.motif === 'bar' ? { borderColor: tone.rule } : undefined}>
        {eyebrow ? (
          <div className="flex items-center gap-1.5 min-w-0 text-[10px] font-medium tracking-wide" style={{ color: tone.accent }}>
            {tone.motif === 'rule' ? <span className="w-1.5 h-1.5 rounded-full shrink-0 opacity-85" style={{ background: tone.rule }} /> : null}
            <span className="truncate">{eyebrow}</span>
          </div>
        ) : tone.motif !== 'bar' ? (
          <span className="block w-5 h-[1.5px] rounded-full opacity-80" style={{ background: tone.rule }} />
        ) : null}
        <div className={`${headlineClass} font-semibold text-[var(--text-primary)] leading-snug break-words`}>{headline}</div>
        {meta || hint.cloud ? (
          <div className="flex items-center gap-1 min-w-0 text-[10px] text-[var(--text-dim)] tabular-nums">
            {hint.cloud ? <Cloud className="w-2.5 h-2.5 shrink-0 text-[var(--text-faint)]" aria-hidden="true" /> : null}
            <span className={layout === 'poster' ? 'line-clamp-2 break-words' : 'truncate'}>{meta || '网盘'}</span>
          </div>
        ) : null}
      </div>
    </div>
  );
};
