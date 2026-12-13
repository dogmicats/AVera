import { useState, type ReactNode } from 'react';
import {
  ChevronRight, Clapperboard, Cpu, Film, Flame, FolderOpen, Globe, Layers, Sparkles, Tv, Video,
} from 'lucide-react';

const CATEGORY_THEMES = {
  jav: { kicker: 'JAV', accent: '#E86A92', glow: 'rgba(217, 83, 130, 0.34)', base: '#161019', icon: Film },
  fc2: { kicker: 'FC2', accent: '#E8A254', glow: 'rgba(224, 145, 69, 0.30)', base: '#18130E', icon: Flame },
  cn_selfie: { kicker: 'CREATOR', accent: '#B878FA', glow: 'rgba(168, 85, 247, 0.32)', base: '#15101D', icon: Sparkles },
  cn: { kicker: 'STUDIO', accent: '#EB7363', glow: 'rgba(224, 90, 71, 0.30)', base: '#1A1112', icon: Clapperboard },
  western: { kicker: 'WESTERN', accent: '#60A5FA', glow: 'rgba(59, 130, 246, 0.30)', base: '#0F1420', icon: Globe },
  anime: { kicker: 'ANIME', accent: '#2DD4BF', glow: 'rgba(20, 184, 166, 0.30)', base: '#0E1818', icon: Tv },
  comic_3d: { kicker: 'AI · 3D', accent: '#818CF8', glow: 'rgba(99, 102, 241, 0.32)', base: '#121220', icon: Cpu },
  clip: { kicker: 'CLIPS', accent: '#CBD5E1', glow: 'rgba(148, 163, 184, 0.24)', base: '#14161C', icon: Video },
  group: { kicker: 'GROUP', accent: 'var(--ink)', glow: 'rgba(var(--accent-rgb), 0.32)', base: '#17111A', icon: Layers },
  folder: { kicker: 'FOLDER', accent: '#93B4E8', glow: 'rgba(139, 157, 195, 0.26)', base: '#13161E', icon: FolderOpen },
};

interface CategoryCoverCardProps {
  themeKey: string;
  title: string;
  countLabel: string;
  badgeText?: string;
  posters?: string[];
  customCover?: string;
  hasCustomCover?: boolean;
  onClick: () => void;
  topRightOverlay?: ReactNode;
  className?: string;
}

// Front first. Keep the stage isolated so its z-index never covers the text or menu.
const FAN_LAYOUTS = [
  [],
  [
    'w-[46%] shadow-[0_14px_30px_rgba(0,0,0,0.8)] ring-white/25 -rotate-3 translate-y-1 group-hover:rotate-0 group-hover:scale-[1.05]',
  ],
  [
    'w-[46%] rotate-3 translate-x-2 z-20 ring-white/30 shadow-2xl group-hover:rotate-6 group-hover:translate-x-3',
    'w-[42%] -rotate-10 -translate-x-3 translate-y-2 opacity-80 brightness-80 shadow-xl ring-white/15 group-hover:-rotate-[14deg] group-hover:-translate-x-5',
  ],
  [
    'w-[46%] shadow-[0_14px_30px_rgba(0,0,0,0.8)] ring-white/30 -rotate-2 translate-y-1 z-20 group-hover:rotate-0 group-hover:-translate-y-0.5 group-hover:scale-[1.05]',
    'w-[42%] shadow-xl ring-white/15 -rotate-12 -translate-x-5 translate-y-2.5 scale-[0.86] opacity-75 brightness-75 group-hover:-rotate-[15deg] group-hover:-translate-x-7',
    'w-[42%] shadow-xl ring-white/15 rotate-11 translate-x-5 translate-y-3 scale-[0.84] opacity-75 brightness-75 group-hover:rotate-[14deg] group-hover:translate-x-7',
  ],
];

export function CategoryCoverCard({
  themeKey, title, countLabel, badgeText, posters = [], customCover, hasCustomCover,
  onClick, topRightOverlay, className = '',
}: CategoryCoverCardProps) {
  const theme = Object.hasOwn(CATEGORY_THEMES, themeKey)
    ? CATEGORY_THEMES[themeKey as keyof typeof CATEGORY_THEMES]
    : CATEGORY_THEMES.group;
  const Icon = theme.icon;
  const [failedUrls, setFailedUrls] = useState<Set<string>>(() => new Set());
  const markFailed = (url: string) => setFailedUrls((prev) => prev.has(url) ? prev : new Set(prev).add(url));
  const visible = [...new Set(posters)].filter((url) => url?.trim() && !failedUrls.has(url)).slice(0, 3);
  const custom = hasCustomCover && customCover && !failedUrls.has(customCover) ? customCover : '';
  const caption = (
    <span className="block min-w-0">
      <span className="text-sm sm:text-[15px] font-bold text-white leading-snug line-clamp-2 drop-shadow break-words @max-[200px]:text-xs @max-[150px]:line-clamp-1">
        {title}
      </span>
      <span className="text-[11px] text-white/70 tabular-nums mt-0.5 flex items-center gap-1 whitespace-nowrap">
        {countLabel}
        <ChevronRight className="size-3 shrink-0 group-hover:translate-x-0.5 transition-transform" />
      </span>
    </span>
  );

  return (
    <div className={`group @container relative min-w-0 select-none ${className}`}>
      <button
        type="button"
        onClick={onClick}
        aria-label={`${title}，${countLabel}`}
        className="block w-full text-left cursor-pointer aspect-[16/9] rounded-2xl overflow-hidden border border-[var(--stroke)] group-hover:border-[var(--accent)] transition-all duration-300 shadow-lg relative isolate focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
        style={{ backgroundColor: theme.base }}
      >
        {custom ? (
          <>
            <img
              src={custom} alt="" loading="lazy" onError={() => markFailed(custom)}
              className="absolute inset-0 w-full h-full object-cover object-[50%_18%] group-hover:scale-105 transition-transform duration-500"
            />
            <span className="absolute inset-0 bg-gradient-to-t from-black/90 via-black/30 to-transparent" />
            <span className="absolute bottom-3 inset-x-3.5">{caption}</span>
          </>
        ) : (
          <>
            {visible[0] && (
              <img
                src={visible[0]} alt="" loading="lazy"
                className="absolute inset-0 w-full h-full object-cover opacity-[0.14] blur-2xl scale-125 pointer-events-none"
              />
            )}
            <span
              className="absolute inset-0"
              style={{ background: `radial-gradient(circle at 75% 54%, ${theme.glow}, transparent 68%)` }}
            />
            <span aria-hidden="true" className="absolute inset-y-0 right-0 w-[58%] flex items-center justify-center pointer-events-none isolate">
              {visible.length ? visible.map((url, i) => (
                <img
                  key={url} src={url} alt="" loading="lazy" onError={() => markFailed(url)}
                  className={`absolute aspect-[2/3] rounded-lg object-cover object-top ring-1 transition-all duration-500 ${FAN_LAYOUTS[visible.length][i]}`}
                />
              )) : (
                <span className="relative flex items-center justify-center w-16 h-20 max-h-[72%] max-w-[60%]">
                  <span className="absolute inset-0 rotate-12 translate-x-1.5 rounded-xl bg-white/[0.04] border border-white/10" />
                  <span className="absolute inset-0 rounded-xl bg-white/[0.06] border border-white/15 backdrop-blur-md flex items-center justify-center shadow-2xl -rotate-6 group-hover:rotate-0 transition-transform duration-500">
                    <Icon className="size-7" strokeWidth={1.5} color={theme.accent} />
                  </span>
                </span>
              )}
            </span>
            <span
              className="absolute inset-0"
              style={{ background: `linear-gradient(95deg, ${theme.base} 0%, ${theme.base}ee 42%, transparent 76%)` }}
            />
            <span className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-white/25 to-transparent" />
            <span className="relative z-20 h-full w-[56%] p-3.5 sm:p-4 @max-[215px]:p-2 flex flex-col justify-between">
              <span className="inline-flex items-center gap-1.5 self-start max-w-full rounded-full bg-white/[0.06] border border-white/10 px-2 py-0.5 text-[10px] font-bold tracking-[0.14em] uppercase text-white/85 @max-[200px]:text-[8px] @max-[200px]:px-1.5">
                <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ backgroundColor: theme.accent }} />
                <span className="truncate">{badgeText ?? theme.kicker}</span>
              </span>
              {caption}
            </span>
          </>
        )}
      </button>
      {topRightOverlay}
      {custom ? (
        <div className="h-6 overflow-hidden -mt-0.5 rounded-b-2xl pointer-events-none lib-reflection-mask opacity-60">
          <img src={custom} alt="" loading="lazy" className="block w-full aspect-[16/9] object-cover object-[50%_18%] -scale-y-100" />
        </div>
      ) : (
        <div
          className="h-4 -mt-0.5 rounded-b-2xl pointer-events-none opacity-45 group-hover:opacity-75 transition-opacity"
          style={{ background: `radial-gradient(ellipse at 65% 0%, ${theme.glow}, transparent 72%)` }}
        />
      )}
    </div>
  );
}
