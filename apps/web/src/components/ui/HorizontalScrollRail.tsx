import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, LayoutGrid, Rows3 } from 'lucide-react';

interface HorizontalScrollRailProps {
  children: React.ReactNode;
  className?: string;
  trackClassName?: string;
  wrapClassName?: string;
  ariaLabel?: string;
  /** Optional expandable mode: lets desktop users toggle between horizontal rail and multi-row wrap grid. */
  expandable?: boolean;
  expandLabel?: string;
  collapseLabel?: string;
  /** Optional external ref forwarded to the scrollable container. */
  railRef?: React.RefObject<HTMLDivElement | null>;
}

/**
 * Reusable desktop-friendly horizontal scroll rail:
 * - Auto-detects overflow via ResizeObserver + scroll listener
 * - Shows floating left/right glass chevrons with soft edge fade masks
 * - Converts vertical mouse-wheel scrolling into smooth horizontal scrolling when overflowing
 * - Optional one-click expand/collapse toggle into a multi-row wrapped grid
 */
export const HorizontalScrollRail: React.FC<HorizontalScrollRailProps> = ({
  children,
  className = '',
  trackClassName = 'flex items-center gap-2 pb-0.5',
  wrapClassName = 'flex flex-wrap items-center gap-2',
  ariaLabel,
  expandable = false,
  expandLabel = '展开全部',
  collapseLabel = '收起横排',
  railRef,
}) => {
  const internalRef = useRef<HTMLDivElement | null>(null);
  const elRef = railRef ?? internalRef;
  const edgeLatchRef = useRef<{ dir: -1 | 1; until: number } | null>(null);
  const [canLeft, setCanLeft] = useState(false);
  const [canRight, setCanRight] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const measure = useCallback(() => {
    const el = elRef.current;
    if (!el || expanded) {
      setCanLeft(false);
      setCanRight(false);
      return;
    }
    const maxScroll = el.scrollWidth - el.clientWidth;
    setCanLeft(el.scrollLeft > 4);
    setCanRight(maxScroll - el.scrollLeft > 4);
  }, [elRef, expanded]);

  useEffect(() => {
    measure();
    const el = elRef.current;
    if (!el || expanded) return;
    const onScroll = () => measure();
    el.addEventListener('scroll', onScroll, { passive: true });
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => measure());
      ro.observe(el);
      if (el.firstElementChild) ro.observe(el.firstElementChild);
    }
    const timer = window.setTimeout(measure, 120);
    return () => {
      window.clearTimeout(timer);
      el.removeEventListener('scroll', onScroll);
      ro?.disconnect();
    };
  }, [elRef, expanded, measure, children]);

  useEffect(() => {
    const el = elRef.current;
    if (!el || expanded) {
      edgeLatchRef.current = null;
      return;
    }

    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey) return;
      const maxScroll = el.scrollWidth - el.clientWidth;
      if (maxScroll <= 4) return;

      if (Math.abs(e.deltaY) >= Math.abs(e.deltaX) && e.deltaY !== 0) {
        const delta =
          e.deltaMode === 1
            ? e.deltaY * 28
            : e.deltaMode === 2
              ? e.deltaY * el.clientWidth * 0.85
              : e.deltaY;
        const dir: -1 | 1 = delta < 0 ? -1 : 1;
        const atEdge = (dir < 0 && el.scrollLeft <= 1) || (dir > 0 && el.scrollLeft >= maxScroll - 1);
        const now = performance.now();

        if (!atEdge) {
          e.preventDefault();
          e.stopPropagation();
          const next = Math.max(0, Math.min(maxScroll, el.scrollLeft + delta));
          el.scrollLeft = next;
          if ((dir < 0 && next <= 1) || (dir > 0 && next >= maxScroll - 1)) {
            edgeLatchRef.current = { dir, until: now + 380 };
          } else {
            edgeLatchRef.current = null;
          }
        } else if (
          edgeLatchRef.current &&
          edgeLatchRef.current.dir === dir &&
          now < edgeLatchRef.current.until
        ) {
          e.preventDefault();
          e.stopPropagation();
        } else {
          edgeLatchRef.current = null;
        }
      }
    };

    el.addEventListener('wheel', onWheel, { passive: false });
    return () => {
      el.removeEventListener('wheel', onWheel);
      edgeLatchRef.current = null;
    };
  }, [elRef, expanded]);

  const scrollByStep = (dir: -1 | 1) => {
    const el = elRef.current;
    if (!el) return;
    const step = Math.max(220, Math.round(el.clientWidth * 0.68));
    el.scrollBy({ left: dir * step, behavior: 'smooth' });
  };

  if (expanded) {
    return (
      <div className={`space-y-2 min-w-0 ${className}`} aria-label={ariaLabel}>
        <div className={wrapClassName}>{children}</div>
        {expandable ? (
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => setExpanded(false)}
              className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] bg-white/[0.06] hover:bg-white/[0.11] border border-white/[0.1] text-[var(--text-dim)] hover:text-white transition-colors cursor-pointer"
            >
              <Rows3 className="w-3 h-3" />
              <span>{collapseLabel}</span>
            </button>
          </div>
        ) : null}
      </div>
    );
  }

  const fadeMask = canLeft && canRight
    ? 'linear-gradient(to right, transparent 0px, #000 28px, #000 calc(100% - 28px), transparent 100%)'
    : canLeft
      ? 'linear-gradient(to right, transparent 0px, #000 28px, #000 100%)'
      : canRight
        ? 'linear-gradient(to right, #000 0px, #000 calc(100% - 28px), transparent 100%)'
        : undefined;
  const trackStyle: React.CSSProperties | undefined = fadeMask
    ? { maskImage: fadeMask, WebkitMaskImage: fadeMask }
    : undefined;

  return (
    <div className={`relative flex items-center min-w-0 ${className}`} aria-label={ariaLabel}>
      <div
        ref={elRef}
        style={trackStyle}
        className={`flex-1 min-w-0 overflow-x-auto overscroll-x-contain no-scrollbar ${trackClassName}`}
      >
        {children}
      </div>

      {canLeft ? (
        <div className="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-0.5 z-10">
          <button
            type="button"
            aria-label="向左滚动"
            onClick={() => scrollByStep(-1)}
            className="pointer-events-auto w-7 h-7 rounded-full bg-[var(--bg-raised)]/95 hover:bg-[var(--soft)] border border-white/15 hover:border-[rgba(var(--ink-rgb),0.5)] text-white/90 hover:text-[var(--ink)] flex items-center justify-center shadow-[0_4px_14px_rgba(0,0,0,0.45)] backdrop-blur-md transition-all cursor-pointer"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
        </div>
      ) : null}

      {canRight ? (
        <div className="pointer-events-none absolute inset-y-0 right-0 flex items-center pr-0.5 z-10 gap-1">
          <button
            type="button"
            aria-label="向右滚动"
            onClick={() => scrollByStep(1)}
            className="pointer-events-auto w-7 h-7 rounded-full bg-[var(--bg-raised)]/95 hover:bg-[var(--soft)] border border-white/15 hover:border-[rgba(var(--ink-rgb),0.5)] text-white/90 hover:text-[var(--ink)] flex items-center justify-center shadow-[0_4px_14px_rgba(0,0,0,0.45)] backdrop-blur-md transition-all cursor-pointer"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
          {expandable ? (
            <button
              type="button"
              title={expandLabel}
              onClick={() => setExpanded(true)}
              className="pointer-events-auto inline-flex items-center gap-1 h-7 rounded-full px-2.5 bg-[var(--bg-raised)]/95 hover:bg-[var(--soft)] border border-white/15 hover:border-[rgba(var(--ink-rgb),0.5)] text-[11px] font-medium text-white/85 hover:text-[var(--ink)] shadow-[0_4px_14px_rgba(0,0,0,0.45)] backdrop-blur-md transition-all cursor-pointer"
            >
              <LayoutGrid className="w-3 h-3" />
              <span className="hidden sm:inline">{expandLabel}</span>
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};
