import React, { useEffect, useMemo, useRef, useState } from 'react';
import { BookOpen, Clapperboard, Film } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { scheduleImage } from '@/adapters/imageQueue';

export interface PlotTagArtLike {
  cover?: string | null;
  covers?: Array<string | null | undefined> | null;
}

/** Collect raw cover candidates for a plot tag in priority order. */
export function collectPlotTagArt(tag?: PlotTagArtLike | null): string[] {
  if (!tag) return [];
  const out: string[] = [];
  if (tag.cover) out.push(tag.cover);
  if (Array.isArray(tag.covers)) {
    for (const c of tag.covers) {
      if (c) out.push(c);
    }
  }
  return out;
}

export interface SceneArtProps {
  /** Candidate media URLs (raw or resolved), tried strictly in deduplicated order without looping. */
  sources?: Array<string | null | undefined>;
  alt?: string;
  /** Optional readable label for the fallback surface (e.g. chapter title or plot tag name). */
  label?: string;
  /** Optional concise category / scene cue for the fallback surface. */
  hint?: string;
  /** Visual framing preset matching the host card. */
  variant?: 'plot' | 'scene' | 'portal';
  /** Position absolutely to fill a positioned host card (e.g. Discover portal card). */
  fill?: boolean;
  /** Additional classes for the root container. */
  className?: string;
  /** Additional classes for the rendered <img> (e.g. hover scale / object position). */
  imgClassName?: string;
  /** Opacity class applied once the image loads cleanly (default: opacity-100). */
  readyOpacityClass?: string;
  loading?: 'lazy' | 'eager';
  /** Reject tall portrait posters from stretching into landscape plot/scene frames. */
  rejectPortrait?: boolean;
}

export const SceneArt: React.FC<SceneArtProps> = ({
  sources,
  alt = '',
  label,
  hint,
  variant = 'plot',
  fill = false,
  className = '',
  imgClassName = '',
  readyOpacityClass = 'opacity-100',
  loading = 'lazy',
  rejectPortrait = true,
}) => {
  const candidates = useMemo(() => {
    if (!sources || sources.length === 0) return [];
    const seen = new Set<string>();
    const out: string[] = [];
    for (const raw of sources) {
      if (typeof raw !== 'string') continue;
      const trimmed = raw.trim();
      if (!trimmed) continue;
      const resolved = transport.resolveMediaUrl(trimmed)?.trim() || '';
      if (!resolved || seen.has(resolved)) continue;
      seen.add(resolved);
      out.push(resolved);
    }
    return out;
  }, [sources]);

  const sourcesKey = candidates.join('\n');
  const [attempt, setAttempt] = useState<{ key: string; idx: number }>({
    key: sourcesKey,
    idx: 0,
  });
  const [readySrc, setReadySrc] = useState('');
  const imgRef = useRef<HTMLImageElement | null>(null);

  const activeIdx = attempt.key === sourcesKey ? attempt.idx : 0;
  const currentSrc = activeIdx < candidates.length ? candidates[activeIdx] : '';
  const isReady = Boolean(currentSrc && readySrc === currentSrc);
  const queueEager = loading === 'eager';
  React.useLayoutEffect(() => {
    const img = imgRef.current;
    if (!img) return;
    if (!currentSrc) {
      img.removeAttribute('src');
      return;
    }
    return scheduleImage(img, currentSrc, queueEager);
  }, [currentSrc, queueEager]);

  const advance = (failedIdx: number) => {
    setReadySrc((prev) => (prev === candidates[failedIdx] ? '' : prev));
    setAttempt((prev) => {
      const curIdx = prev.key === sourcesKey ? prev.idx : 0;
      if (curIdx !== failedIdx) return prev;
      return { key: sourcesKey, idx: Math.min(candidates.length, failedIdx + 1) };
    });
  };

  const validateAndMarkReady = (el: HTMLImageElement, src: string, idx: number) => {
    const w = el.naturalWidth;
    const h = el.naturalHeight;
    if (w <= 0 || h <= 0) {
      advance(idx);
      return;
    }
    if (rejectPortrait && h > w * 1.15) {
      advance(idx);
      return;
    }
    setReadySrc(src);
  };

  useEffect(() => {
    if (!currentSrc) return;
    const el = imgRef.current;
    // NOTE: For <img loading="lazy"> below the fold, Chromium reports complete === true with
    // naturalWidth === 0 BEFORE the image enters the viewport and starts fetching.
    // Never advance/discard candidates on (complete && naturalWidth === 0) — let onError handle real failures.
    if (el && el.complete && el.naturalWidth > 0 && el.naturalHeight > 0) {
      validateAndMarkReady(el, currentSrc, activeIdx);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentSrc, activeIdx, sourcesKey, rejectPortrait]);

  const FallbackIcon =
    variant === 'scene' ? Clapperboard : variant === 'portal' ? BookOpen : Film;

  const ambientBackground =
    variant === 'portal'
      ? 'radial-gradient(ellipse at 22% 24%, color-mix(in srgb, var(--gold) 22%, transparent), transparent 60%), radial-gradient(ellipse at 84% 76%, color-mix(in srgb, var(--accent) 22%, transparent), transparent 58%), linear-gradient(150deg, var(--card-hi), var(--card))'
      : variant === 'scene'
        ? 'radial-gradient(ellipse at 50% 34%, color-mix(in srgb, var(--accent) 20%, transparent), transparent 64%), radial-gradient(ellipse at 86% 84%, color-mix(in srgb, var(--accent-2) 16%, transparent), transparent 56%), linear-gradient(160deg, var(--card-hi), var(--card))'
        : 'radial-gradient(ellipse at 20% 24%, color-mix(in srgb, var(--accent) 22%, transparent), transparent 60%), radial-gradient(ellipse at 84% 28%, color-mix(in srgb, var(--gold) 16%, transparent), transparent 56%), linear-gradient(155deg, var(--card-hi), var(--card))';

  return (
    <div
      className={[
        fill ? 'absolute inset-0' : 'relative w-full h-full',
        'overflow-hidden bg-[var(--card)] select-none',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
    >
      {/* Token-tinted atmospheric surface (visible while loading or when no valid landscape scene exists) */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{ background: ambientBackground }}
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-white/10 to-transparent"
      />

      {/* Refined fallback composition when candidates are empty or all failed */}
      {!currentSrc ? (
        variant === 'portal' ? (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 flex items-center justify-end pr-6 pb-8"
          >
            <div className="w-16 h-16 rounded-2xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center opacity-70">
              <FallbackIcon className="w-7 h-7 text-[var(--ink)]" />
            </div>
          </div>
        ) : variant === 'scene' ? (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-1.5 px-4 pb-6 text-center">
            <span className="w-9 h-9 rounded-xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center text-[var(--ink)]">
              <FallbackIcon className="w-4 h-4" />
            </span>
            {label ? (
              <span className="text-xs font-medium text-[var(--text-primary)]/80 line-clamp-1 max-w-full">
                {label}
              </span>
            ) : (
              <span className="text-[11px] text-[var(--text-dim)]">章节画面</span>
            )}
            {hint ? (
              <span className="text-[10px] font-mono text-[var(--text-faint)] tabular-nums truncate max-w-full">
                {hint}
              </span>
            ) : null}
          </div>
        ) : (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-1.5 px-4 pt-3 pb-11 text-center">
            <span className="w-8 h-8 rounded-xl bg-[var(--soft)] border border-[var(--stroke)] flex items-center justify-center text-[var(--ink)]">
              <FallbackIcon className="w-4 h-4" />
            </span>
            {hint ? (
              <span className="text-[10px] tracking-wider text-[var(--text-dim)] truncate max-w-full">
                {hint}
              </span>
            ) : label ? (
              <span className="text-[11px] font-medium text-[var(--text-faint)] truncate max-w-[85%]">
                {label}
              </span>
            ) : null}
          </div>
        )
      ) : null}

      {/* Sequential deduplicated image attempt — unmounts cleanly on exhaustion (zero broken icon) */}
      {currentSrc ? (
        <img
          ref={imgRef}
          key={currentSrc}
          alt={alt}
          loading={loading}
          decoding="async"
          onLoad={(e) => validateAndMarkReady(e.currentTarget, currentSrc, activeIdx)}
          onError={() => advance(activeIdx)}
          className={[
            'absolute inset-0 w-full h-full object-cover transition-opacity duration-300 motion-reduce:transition-none',
            isReady ? readyOpacityClass : 'opacity-0',
            imgClassName,
          ]
            .filter(Boolean)
            .join(' ')}
        />
      ) : null}
    </div>
  );
};
