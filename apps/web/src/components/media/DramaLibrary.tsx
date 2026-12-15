import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChevronDown, ChevronUp, Play } from 'lucide-react';
import { transport } from '@/adapters/transport';

export interface DramaLocalVersion {
  item_id: number;
  source_id: number;
  file_key: string;
  label: string;
  online: boolean;
}

export interface DramaInventoryEpisode {
  number: number;
  season: number;
  label: string;
  listed: boolean;
  versions: DramaLocalVersion[];
}

export interface DramaInventory {
  state: 'ready' | 'unconfigured' | 'ambiguous' | 'pending';
  summary: string;
  missing: string;
  note: string;
  episodes: DramaInventoryEpisode[];
}

export interface DramaPosterProps {
  url?: string;
  title: string;
  className?: string;
  size?: 'sm' | 'md';
}

export interface LocalEpisodesProps {
  library?: DramaInventory;
  newNumbers?: number[];
}

const VALID_STATES = new Set<DramaInventory['state']>(['ready', 'unconfigured', 'ambiguous', 'pending']);
const INITIAL_VISIBLE_LIMIT = 24;

function cleanText(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  return raw.replace(/[\u0000-\u001f\u007f]+/g, ' ').trim();
}

function cleanNotice(raw: unknown): string {
  return cleanText(raw)
    .replace(/https?:\/\/\S+/gi, '外部来源')
    .replace(/[a-z0-9._%+-]+:[^@\s]+@/gi, '')
    .trim();
}

function resolvePosterUrl(raw?: string): string {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (!trimmed || !trimmed.startsWith('/') || trimmed.startsWith('//')) return '';
  if (/[\u0000-\u001f\u007f\s<>'"\\]/.test(trimmed)) return '';
  const pathname = trimmed.split(/[?#]/, 1)[0];
  if (!/^\/api\/v1\/media\/(?:asset|thumb\/[1-9]\d*)$/.test(pathname)) return '';
  const query = new URLSearchParams(trimmed.split('?', 2)[1]);
  if (!query.get('sig') || !query.get('exp')) return '';
  try {
    const resolved = transport.resolveMediaUrl(trimmed);
    return typeof resolved === 'string' ? resolved : '';
  } catch {
    return '';
  }
}

export function normalizeInventory(raw?: DramaInventory): DramaInventory | null {
  if (!raw || typeof raw !== 'object') return null;
  if (!VALID_STATES.has(raw.state)) return null;
  const state = raw.state;
  const episodes: DramaInventoryEpisode[] = Array.isArray(raw.episodes)
    ? raw.episodes
        .filter((ep): ep is DramaInventoryEpisode => Boolean(ep && typeof ep === 'object'))
        .map((ep) => {
          const num = Number(ep.number);
          if (!Number.isInteger(num) || num <= 0) return null;
          const rawSeason = Number(ep.season);
          const season = Number.isInteger(rawSeason) && rawSeason > 0 ? rawSeason : 0;
          const label = cleanText(ep.label) || (season > 0 ? `第 ${season} 季 第 ${num} 集` : `第 ${num} 集`);
          const versions: DramaLocalVersion[] = Array.isArray(ep.versions)
            ? ep.versions
                .filter((v): v is DramaLocalVersion => Boolean(v && typeof v === 'object'))
                .map((v) => {
                  const itemId = Number(v.item_id);
                  if (!Number.isInteger(itemId) || itemId <= 0) return null;
                  const sourceId = Number(v.source_id);
                  if (!Number.isSafeInteger(sourceId) || sourceId <= 0 || v.file_key !== `f${sourceId}`) return null;
                  return {
                    item_id: itemId,
                    source_id: sourceId,
                    file_key: typeof v.file_key === 'string' ? v.file_key.trim() : '',
                    label: cleanText(v.label),
                    online: v.online === true,
                  };
                })
                .filter((v): v is DramaLocalVersion => v !== null)
            : [];
          return {
            number: num,
            season,
            label,
            listed: Boolean(ep.listed),
            versions,
          };
        })
        .filter((ep): ep is DramaInventoryEpisode => ep !== null)
    : [];

  return {
    state,
    summary: cleanNotice(raw.summary),
    missing: state === 'ready' ? cleanNotice(raw.missing) : '',
    note: cleanNotice(raw.note),
    episodes,
  };
}

function hashTitle(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function extractLeadGlyph(text: string): string {
  const cleaned = text.replace(/[\s《》「」『』【】()（）[\]·•\-—_:：,，.。!！?？'"“”‘’/\\|]+/g, '');
  const first = Array.from(cleaned)[0];
  return first ? first.toUpperCase() : '';
}

function formatEpisodeLabel(ep: DramaInventoryEpisode): string {
  const seasonMatch = ep.label.match(/^第\s*(\d+)\s*季\s*第\s*(\d+)\s*集$/);
  if (seasonMatch) {
    return `S${seasonMatch[1]}·第${seasonMatch[2]}集`;
  }
  const epMatch = ep.label.match(/^第\s*(\d+)\s*集$/);
  if (epMatch) {
    return `第${epMatch[1]}集`;
  }
  return ep.label;
}

const POSTER_SURFACES = [
  'radial-gradient(120% 80% at 16% 12%, color-mix(in srgb, var(--accent) 26%, transparent), transparent 64%), linear-gradient(180deg, color-mix(in srgb, var(--soft) 85%, color-mix(in srgb, var(--text-primary) 3%, transparent)) 0%, color-mix(in srgb, var(--bg-root) 52%, transparent) 100%)',
  'radial-gradient(110% 75% at 88% 88%, color-mix(in srgb, var(--gold) 22%, transparent), transparent 64%), linear-gradient(165deg, color-mix(in srgb, var(--text-primary) 6%, transparent) 0%, color-mix(in srgb, var(--soft) 55%, color-mix(in srgb, var(--bg-root) 28%, transparent)) 52%, color-mix(in srgb, var(--bg-root) 56%, transparent) 100%)',
  'radial-gradient(100% 70% at 84% 18%, color-mix(in srgb, var(--ink) 18%, transparent), transparent 62%), linear-gradient(180deg, color-mix(in srgb, var(--text-primary) 5%, transparent) 0%, color-mix(in srgb, var(--bg-root) 48%, transparent) 100%)',
  'radial-gradient(95% 75% at 50% 18%, color-mix(in srgb, var(--ink) 20%, transparent), transparent 68%), radial-gradient(90% 65% at 12% 92%, color-mix(in srgb, var(--gold) 14%, transparent), transparent 60%), linear-gradient(180deg, color-mix(in srgb, var(--text-primary) 4%, transparent) 0%, color-mix(in srgb, var(--bg-root) 54%, transparent) 100%)',
] as const;

export function DramaPoster({ url, title, className = 'w-16 sm:w-[72px]', size = 'sm' }: DramaPosterProps) {
  const displayTitle = cleanText(title) || '未命名剧目';
  const src = useMemo(() => resolvePosterUrl(url), [url]);
  const [failedSrc, setFailedSrc] = useState('');
  const [loadedSrc, setLoadedSrc] = useState('');
  const imgRef = useRef<HTMLImageElement | null>(null);
  const showImage = Boolean(src) && failedSrc !== src;
  const imageLoaded = showImage && loadedSrc === src;

  useEffect(() => {
    const el = imgRef.current;
    if (showImage && el && el.complete && el.naturalWidth > 0) {
      setLoadedSrc(src);
    }
  }, [showImage, src]);

  const variant = useMemo(() => hashTitle(displayTitle) % POSTER_SURFACES.length, [displayTitle]);
  const leadGlyph = useMemo(() => extractLeadGlyph(displayTitle), [displayTitle]);
  const titleChars = useMemo(() => Array.from(displayTitle).length, [displayTitle]);

  const hasCustomAspect = /\baspect-/.test(className);
  const hasCustomRadius = /\brounded-/.test(className);
  const isMd = size === 'md';

  const titleClass = isMd
    ? titleChars <= 6
      ? 'text-[11px] sm:text-lg leading-tight sm:leading-snug line-clamp-3 sm:line-clamp-4'
      : titleChars <= 14
        ? 'text-[11px] sm:text-[15px] leading-tight sm:leading-snug line-clamp-3 sm:line-clamp-4'
        : 'text-[11px] sm:text-[13.5px] leading-tight sm:leading-snug line-clamp-3 sm:line-clamp-4'
    : titleChars <= 6
      ? 'text-xs leading-tight line-clamp-3'
      : 'text-[11px] leading-tight line-clamp-3';

  const glyphPosClass =
    variant === 0
      ? 'top-1.5 right-2 sm:top-2 sm:right-2.5'
      : variant === 1
        ? 'top-1.5 left-2 sm:top-2.5 sm:left-3'
        : variant === 2
          ? 'bottom-1 right-2 sm:bottom-2 sm:right-2.5'
          : 'top-2 right-2.5 sm:top-3 sm:right-3';

  return (
    <div
      className={`relative overflow-hidden border border-[var(--stroke)] bg-white/[0.04] shrink-0 select-none ${
        hasCustomRadius ? '' : 'rounded-xl'
      } ${hasCustomAspect ? '' : 'aspect-[3/4]'} ${className}`}
    >
      {!imageLoaded && (
        <div
          aria-hidden="true"
          style={{ backgroundImage: POSTER_SURFACES[variant] }}
          className={`absolute inset-0 flex flex-col overflow-hidden ${
            variant === 1
              ? isMd
                ? 'justify-center items-center text-center p-2.5 sm:p-4 sm:pt-7'
                : 'justify-center items-center text-center p-2'
              : variant === 2
                ? isMd
                  ? 'justify-end pl-3.5 pr-2 py-2 sm:pl-5 sm:pr-3.5 sm:pb-3.5 sm:pt-8'
                  : 'justify-end pl-3 pr-1.5 py-2'
                : isMd
                  ? 'justify-end p-2 sm:p-3.5 sm:pt-8'
                  : 'justify-end p-2'
          }`}
        >
          {variant === 1 && (
            <span className="pointer-events-none absolute inset-1.5 sm:inset-2 rounded-lg border border-white/[0.08]" />
          )}
          {variant === 2 && (
            <span
              className="pointer-events-none absolute inset-y-0 left-0 w-1.5 sm:w-2.5 border-r border-[var(--stroke-hi)]"
              style={{ backgroundColor: 'color-mix(in srgb, var(--soft) 90%, transparent)' }}
            />
          )}
          {leadGlyph && (
            <span
              className={`pointer-events-none absolute font-bold leading-none text-white opacity-[0.075] ${
                isMd ? 'text-4xl sm:text-7xl' : 'text-4xl'
              } ${glyphPosClass}`}
            >
              {leadGlyph}
            </span>
          )}
          <div className={`relative z-[1] flex flex-col gap-1.5 min-w-0 w-full ${variant === 1 ? 'items-center' : ''}`}>
            {variant === 0 && (
              <span
                className="h-0.5 w-5 sm:w-7 rounded-full"
                style={{ backgroundColor: 'color-mix(in srgb, var(--ink) 65%, transparent)' }}
              />
            )}
            {variant === 1 && (
              <span
                className="h-px w-6 sm:w-9"
                style={{ backgroundColor: 'color-mix(in srgb, var(--gold) 55%, transparent)' }}
              />
            )}
            {variant === 3 && (
              <div className="flex items-center gap-1.5 w-full">
                <span className="size-1 sm:size-1.5 rounded-full bg-[var(--ink)] opacity-75 shrink-0" />
                <span className="h-px flex-1 bg-white/[0.14]" />
              </div>
            )}
            <span className={`font-semibold tracking-tight text-white/95 [overflow-wrap:anywhere] ${titleClass}`}>
              {displayTitle}
            </span>
            {variant === 1 && (
              <span
                className="h-px w-6 sm:w-9"
                style={{ backgroundColor: 'color-mix(in srgb, var(--gold) 45%, transparent)' }}
              />
            )}
          </div>
        </div>
      )}
      {showImage && (
        <img
          ref={imgRef}
          src={src}
          alt={displayTitle}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          onLoad={() => setLoadedSrc(src)}
          onError={() => setFailedSrc(src)}
          className="absolute inset-0 h-full w-full object-cover block"
        />
      )}
    </div>
  );
}

type EpisodeFilter = 'all' | 'local' | 'missing' | 'unread';

export function LocalEpisodes({ library, newNumbers }: LocalEpisodesProps) {
  const navigate = useNavigate();
  const [filter, setFilter] = useState<EpisodeFilter>('all');
  const [showAll, setShowAll] = useState(false);

  const inventory = useMemo(() => normalizeInventory(library), [library]);
  const newSet = useMemo(() => {
    if (!Array.isArray(newNumbers)) return new Set<number>();
    return new Set(newNumbers.filter((n) => Number.isInteger(n) && n > 0));
  }, [newNumbers]);

  if (!inventory) return null;

  const isReady = inventory.state === 'ready';
  const episodes = inventory.episodes;

  const localCount = episodes.filter((ep) => ep.versions.length > 0).length;
  const playableCount = episodes.filter((ep) => ep.versions.some((v) => v.online)).length;
  const missingCount = isReady ? episodes.filter((ep) => ep.listed && ep.versions.length === 0).length : 0;
  const unreadCount = episodes.filter((ep) => newSet.has(ep.number)).length;

  const activeFilter: EpisodeFilter =
    (filter === 'local' && localCount === 0) ||
    (filter === 'missing' && missingCount === 0) ||
    (filter === 'unread' && unreadCount === 0)
      ? 'all'
      : filter;

  const filtered = episodes.filter((ep) => {
    if (activeFilter === 'local') return ep.versions.length > 0;
    if (activeFilter === 'missing') return isReady && ep.listed && ep.versions.length === 0;
    if (activeFilter === 'unread') return newSet.has(ep.number);
    return true;
  });

  const filterTabs: { id: EpisodeFilter; label: string; count: number }[] = [
    { id: 'all', label: '全部', count: episodes.length },
    ...(localCount > 0 && localCount < episodes.length ? [{ id: 'local' as const, label: '本地已收', count: localCount }] : []),
    ...(missingCount > 0 && missingCount < episodes.length ? [{ id: 'missing' as const, label: '本地缺', count: missingCount }] : []),
    ...(unreadCount > 0 && unreadCount < episodes.length ? [{ id: 'unread' as const, label: '新提醒', count: unreadCount }] : []),
  ];
  const showFilters = episodes.length > 6 && filterTabs.length > 1;

  const visible = showAll || filtered.length <= INITIAL_VISIBLE_LIMIT
    ? filtered
    : filtered.slice(0, INITIAL_VISIBLE_LIMIT);
  const hiddenCount = filtered.length - visible.length;

  const openVersion = (v: DramaLocalVersion) => {
    if (v.online && v.file_key) {
      navigate(`/play/${v.item_id}?key=${encodeURIComponent(v.file_key)}`);
      return;
    }
    navigate(`/item/${v.item_id}`);
  };

  const hasStatusLine = Boolean(inventory.summary || inventory.missing || inventory.note);

  return (
    <div className="flex flex-col gap-2 min-w-0">
      {hasStatusLine && (
        <div className="flex flex-col gap-1 min-w-0">
          {(inventory.summary || inventory.missing) && (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] min-w-0">
              {inventory.summary && (
                <span
                  className={`max-w-full break-words ${
                    isReady && playableCount > 0
                      ? 'text-white/95 font-medium'
                      : 'text-[var(--text-dim)]'
                  }`}
                >
                  {inventory.summary}
                </span>
              )}
              {inventory.missing && (
                <span className="text-[var(--gold)] max-w-full break-words">
                  {inventory.summary ? '· ' : ''}
                  {inventory.missing}
                </span>
              )}
            </div>
          )}
          {inventory.note && (
            <p className="text-[11px] text-[var(--text-dim)] leading-snug break-words">{inventory.note}</p>
          )}
        </div>
      )}

      {showFilters && (
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="筛选分集状态">
          {filterTabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              aria-pressed={activeFilter === tab.id}
              onClick={() => {
                setFilter(tab.id);
                setShowAll(false);
              }}
              className={`min-h-8 px-2.5 py-1 rounded-full border text-[11px] inline-flex items-center gap-1 cursor-pointer transition-colors ${
                activeFilter === tab.id
                  ? 'border-[var(--stroke-hi)] bg-[var(--soft)] text-[var(--ink)] font-semibold'
                  : 'border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.09] text-[var(--text-dim)]'
              }`}
            >
              <span>{tab.label}</span>
              <span className="tabular-nums opacity-80">{tab.count}</span>
            </button>
          ))}
        </div>
      )}

      {visible.length > 0 && (
        <div
          className={`flex flex-wrap gap-1.5 min-w-0 ${
            visible.length > 16 ? 'max-h-56 sm:max-h-72 overflow-y-auto overscroll-contain pr-1' : ''
          }`}
        >
          {visible.map((ep, idx) => {
            const isNew = newSet.has(ep.number);
            const isMissing = isReady && ep.listed && ep.versions.length === 0;
            const epKey = `${ep.season}-${ep.number}-${idx}`;
            const compactLabel = formatEpisodeLabel(ep);

            if (ep.versions.length === 1) {
              const v = ep.versions[0];
              if (v.online) {
                return (
                  <button
                    key={epKey}
                    type="button"
                    onClick={() => openVersion(v)}
                    aria-label={v.label ? `播放 ${ep.label} ${v.label}` : `播放 ${ep.label}`}
                    title={v.label ? `播放 ${ep.label}（${v.label}）` : `播放 ${ep.label}`}
                    className={`min-h-8 sm:min-h-9 px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border text-[11px] sm:text-xs inline-flex items-center gap-1 sm:gap-1.5 min-w-0 max-w-full cursor-pointer transition-colors ${
                      isNew
                        ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-white font-semibold hover:bg-white/[0.14]'
                        : 'bg-white/[0.07] border-[var(--stroke-hi)] text-white/95 hover:bg-white/[0.14]'
                    }`}
                  >
                    <Play className="w-3 h-3 shrink-0 text-[var(--ink)] fill-current" />
                    <span className="truncate">{compactLabel}</span>
                    {v.label && (
                      <span className="text-[10px] text-[var(--text-dim)] max-w-[4.5rem] sm:max-w-[7rem] truncate">
                        {v.label}
                      </span>
                    )}
                    {isNew && <span className="text-[10px] text-[var(--ink)] font-semibold shrink-0">新</span>}
                  </button>
                );
              }
              return (
                <button
                  key={epKey}
                  type="button"
                  onClick={() => openVersion(v)}
                  aria-label={`${ep.label}${v.label ? ` ${v.label}` : ''} 离线`}
                  title={`${ep.label}${v.label ? `（${v.label}）` : ''}当前离线，点击查看库内详情`}
                  className={`min-h-8 sm:min-h-9 px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border text-[11px] sm:text-xs inline-flex items-center gap-1 sm:gap-1.5 min-w-0 max-w-full cursor-pointer transition-colors ${
                    isNew
                      ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-white/90 hover:bg-white/[0.12]'
                      : 'bg-white/[0.04] border-[var(--stroke)] text-white/80 hover:bg-white/[0.10]'
                  }`}
                >
                  <span className="truncate">{compactLabel}</span>
                  {v.label && (
                    <span className="text-[10px] text-[var(--text-dim)] max-w-[4.5rem] sm:max-w-[7rem] truncate">
                      {v.label}
                    </span>
                  )}
                  <span className="text-[10px] text-[var(--gold)] font-medium shrink-0">离线</span>
                  {isNew && <span className="text-[10px] text-[var(--ink)] font-semibold shrink-0">新</span>}
                </button>
              );
            }

            if (ep.versions.length > 1) {
              return (
                <div
                  key={epKey}
                  className={`w-full rounded-xl border p-2 flex flex-wrap items-center gap-1.5 min-w-0 ${
                    isNew ? 'border-[var(--stroke-hi)] bg-[var(--soft)]' : 'border-[var(--stroke)] bg-white/[0.03]'
                  }`}
                >
                  <div className="flex items-center gap-1.5 mr-1 min-w-0">
                    <span className="text-[11px] sm:text-xs font-semibold text-white truncate" title={ep.label}>
                      {compactLabel}
                    </span>
                    <span className="text-[10px] text-[var(--text-dim)] tabular-nums shrink-0">{ep.versions.length} 个版本</span>
                    {isNew && <span className="text-[10px] text-[var(--ink)] font-semibold shrink-0">新</span>}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                    {ep.versions.map((v, vIdx) => {
                      const verLabel = v.label || `版本 ${vIdx + 1}`;
                      return v.online ? (
                        <button
                          key={`${v.item_id}-${v.source_id}-${v.file_key}-${vIdx}`}
                          type="button"
                          aria-label={`${ep.label} ${verLabel} 播放`}
                          onClick={() => openVersion(v)}
                          className="min-h-8 sm:min-h-9 px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border border-[var(--stroke-hi)] bg-white/[0.07] hover:bg-white/[0.14] text-[11px] sm:text-xs text-white inline-flex items-center gap-1.5 min-w-0 max-w-full cursor-pointer transition-colors"
                        >
                          <Play className="w-3 h-3 shrink-0 text-[var(--ink)] fill-current" />
                          <span className="truncate">{verLabel}</span>
                        </button>
                      ) : (
                        <button
                          key={`${v.item_id}-${v.source_id}-${v.file_key}-${vIdx}`}
                          type="button"
                          aria-label={`${ep.label} ${verLabel} 离线`}
                          onClick={() => openVersion(v)}
                          title="该版本当前离线，点击查看库内详情"
                          className="min-h-8 sm:min-h-9 px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.10] text-[11px] sm:text-xs text-white/80 inline-flex items-center gap-1.5 min-w-0 max-w-full cursor-pointer transition-colors"
                        >
                          <span className="truncate">{verLabel}</span>
                          <span className="text-[10px] text-[var(--gold)] font-medium shrink-0">离线</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            }

            if (isMissing) {
              return (
                <span
                  key={epKey}
                  title={`${ep.label} 本地缺`}
                  className={`min-h-8 sm:min-h-9 px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border border-dashed text-[11px] sm:text-xs inline-flex items-center gap-1 sm:gap-1.5 min-w-0 max-w-full ${
                    isNew
                      ? 'border-[var(--stroke-hi)] bg-[var(--soft)] text-white/85'
                      : 'border-[var(--stroke)] bg-white/[0.02] text-[var(--text-dim)]'
                  }`}
                >
                  <span className="truncate">{compactLabel}</span>
                  <span className="text-[10px] text-[var(--gold)] shrink-0">本地缺</span>
                  {isNew && <span className="text-[10px] text-[var(--ink)] font-semibold shrink-0">新</span>}
                </span>
              );
            }

            return (
              <span
                key={epKey}
                title={ep.label}
                className={`min-h-8 sm:min-h-9 px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border text-[11px] sm:text-xs inline-flex items-center gap-1 sm:gap-1.5 min-w-0 max-w-full ${
                  isNew
                    ? 'border-[var(--stroke-hi)] bg-[var(--soft)] text-[var(--ink)]'
                    : 'border-[var(--stroke)] bg-white/[0.02] text-[var(--text-dim)]'
                }`}
              >
                <span className="truncate">{compactLabel}</span>
                {isNew && <span className="text-[10px] font-semibold shrink-0">新</span>}
              </span>
            );
          })}
        </div>
      )}

      {filtered.length > INITIAL_VISIBLE_LIMIT && (
        <div className="flex items-center">
          <button
            type="button"
            onClick={() => setShowAll((prev) => !prev)}
            className="min-h-8 px-3 py-1 rounded-full border border-[var(--stroke)] bg-white/[0.04] hover:bg-white/[0.10] text-[11px] text-white/80 inline-flex items-center gap-1 cursor-pointer transition-colors"
          >
            {showAll ? (
              <>
                <ChevronUp className="w-3.5 h-3.5" />
                <span>收起部分分集</span>
              </>
            ) : (
              <>
                <ChevronDown className="w-3.5 h-3.5" />
                <span>展开其余 {hiddenCount} 集（共 {filtered.length} 集）</span>
              </>
            )}
          </button>
        </div>
      )}
    </div>
  );
}
