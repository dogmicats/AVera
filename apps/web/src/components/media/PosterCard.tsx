import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Eye, Heart, Play, Star } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchHighlights, fetchPreviewMeta } from '@/api/client';
import { formatTime } from '@/adapters/player';
import { useApp } from '@/state/appStore';
import { formatDisplayTitle, MarkBadges } from '@/components/media/MarkBadges';
import type { HighlightItem, MediaItem, PreviewMeta } from '@/types/amane';

type ScrubData =
  | { kind: 'sprite'; meta: PreviewMeta; spriteUrl: string }
  | { kind: 'frames'; frames: HighlightItem[] }
  | { kind: 'none' };

const scrubCache = new Map<number, ScrubData>();

interface PosterCardProps {
  item: MediaItem;
  list?: MediaItem[];
  variant?: 'poster' | 'landscape' | 'compact';
  showReason?: boolean;
  onQuickFav?: (item: MediaItem) => void;
}

export const PosterCard: React.FC<PosterCardProps> = ({
  item,
  list,
  variant = 'poster',
  showReason = false,
  onQuickFav,
}) => {
  const navigate = useNavigate();
  const { setHoverContext, openQuickLook, prefs, cardTitleFields } = useApp();

  const [hovered, setHovered] = useState(false);
  const [scrubData, setScrubData] = useState<ScrubData | null>(() => scrubCache.get(item.id) ?? null);
  const [scrubRatio, setScrubRatio] = useState(-1);
  const hoverTimerRef = useRef<number | null>(null);

  const imgRaw = variant === 'landscape' ? item.fanart || item.poster : item.poster || item.fanart;
  const baseImg = transport.resolveMediaUrl(imgRaw);

  useEffect(() => {
    return () => {
      if (hoverTimerRef.current) window.clearTimeout(hoverTimerRef.current);
    };
  }, []);

  const handleMouseEnter = useCallback(() => {
    setHovered(true);
    setHoverContext(item, list);
    if (!prefs.hoverScrub || scrubCache.has(item.id)) return;

    // Stash 悬停擦洗预览：悬停 300ms 优先拉取 preview 雪碧图，无雪碧图则优雅回落到 highlights 关键帧
    hoverTimerRef.current = window.setTimeout(async () => {
      try {
        const pm = await fetchPreviewMeta(item.id);
        if (pm.ok && pm.url && (pm.count || 0) > 1 && (pm.cols || 0) > 0 && (pm.rows || 0) > 0) {
          const entry: ScrubData = {
            kind: 'sprite',
            meta: pm,
            spriteUrl: transport.resolveMediaUrl(pm.url),
          };
          scrubCache.set(item.id, entry);
          setScrubData(entry);
          return;
        }
      } catch {
        // fallback to highlights
      }
      try {
        const res = await fetchHighlights(item.id);
        if (res.items && res.items.length > 0) {
          const entry: ScrubData = { kind: 'frames', frames: res.items };
          scrubCache.set(item.id, entry);
          setScrubData(entry);
          return;
        }
      } catch {
        // ignore
      }
      scrubCache.set(item.id, { kind: 'none' });
      setScrubData({ kind: 'none' });
    }, 300);
  }, [item, list, prefs.hoverScrub, setHoverContext]);

  const handleMouseLeave = useCallback(() => {
    setHovered(false);
    setScrubRatio(-1);
    setHoverContext(null);
    if (hoverTimerRef.current) {
      window.clearTimeout(hoverTimerRef.current);
      hoverTimerRef.current = null;
    }
  }, [setHoverContext]);

  const handleMouseMove = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    if (!prefs.hoverScrub) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(0.999, (e.clientX - rect.left) / Math.max(1, rect.width)));
    setScrubRatio(ratio);
  }, [prefs.hoverScrub]);

  // 计算擦洗态（雪碧图或高光帧）
  let scrubTimeSec: number | null = null;
  let activeFrameUrl = '';
  let spriteStyle: React.CSSProperties | null = null;
  let frameIndex = -1;
  let frameCount = 0;

  if (hovered && prefs.hoverScrub && scrubRatio >= 0 && scrubData) {
    if (scrubData.kind === 'sprite') {
      const cols = scrubData.meta.cols || 10;
      const rows = scrubData.meta.rows || 10;
      const count = scrubData.meta.count || cols * rows;
      const idx = Math.min(count - 1, Math.floor(scrubRatio * count));
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      const posX = cols > 1 ? (col / (cols - 1)) * 100 : 0;
      const posY = rows > 1 ? (row / (rows - 1)) * 100 : 0;
      spriteStyle = {
        backgroundImage: `url("${scrubData.spriteUrl}")`,
        backgroundSize: `${cols * 100}% ${rows * 100}%`,
        backgroundPosition: `${posX}% ${posY}%`,
        backgroundRepeat: 'no-repeat',
      };
      const dur = scrubData.meta.duration || item.duration || count * (scrubData.meta.interval || 10);
      scrubTimeSec = scrubRatio * dur;
      frameIndex = idx;
      frameCount = count;
    } else if (scrubData.kind === 'frames' && scrubData.frames.length > 0) {
      const idx = Math.min(scrubData.frames.length - 1, Math.floor(scrubRatio * scrubData.frames.length));
      const fr = scrubData.frames[idx];
      activeFrameUrl = transport.resolveMediaUrl(fr.url);
      scrubTimeSec = fr.t;
      frameIndex = idx;
      frameCount = scrubData.frames.length;
    }
  }

  const displaySrc = activeFrameUrl || baseImg;
  const progress =
    item.duration && item.duration > 0 && item.position && item.position > 0
      ? Math.min(100, Math.round((item.position / item.duration) * 100))
      : 0;

  const aspectClass =
    variant === 'landscape' ? 'aspect-video' : variant === 'compact' ? 'aspect-[3/4]' : 'aspect-[116/164]';

  return (
    <div
      className="group relative flex flex-col cursor-pointer select-none"
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      onMouseMove={handleMouseMove}
      onClick={() => navigate(`/item/${item.id}`)}
    >
      <div
        className={[
          'relative w-full overflow-hidden rounded-[var(--r-img)] bg-[var(--card)] border border-[var(--stroke)]',
          'transition-all duration-200 group-hover:border-[rgba(var(--ink-rgb),0.45)] group-hover:-translate-y-0.5',
          'group-hover:shadow-[0_12px_32px_rgba(0,0,0,0.52)]',
          aspectClass,
        ].join(' ')}
      >
        {spriteStyle ? (
          <div className="w-full h-full" style={spriteStyle} />
        ) : displaySrc ? (
          <img
            src={displaySrc}
            alt={item.title || item.number}
            loading="lazy"
            className={[
              'w-full h-full object-cover transition-transform duration-500 group-hover:scale-[1.03]',
              variant === 'landscape' ? 'object-[50%_18%]' : 'object-top',
            ].join(' ')}
          />
        ) : (
          <div className="w-full h-full flex items-center justify-center text-xs text-[var(--text-faint)]">
            {item.number}
          </div>
        )}

        {/* 底部渐隐暗角 */}
        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-20 bg-gradient-to-t from-black/85 via-black/35 to-transparent" />

        {/* 左上角统一 Marks 徽标（严格只消费服务端 compute_marks，零前端私推） */}
        <div className="absolute top-2 left-2 z-10">
          <MarkBadges
            marks={item.marks}
            hasChapters={Boolean(item.has_chapters)}
            isOffline={item.is_online === false}
            size="xs"
            max={4}
          />
        </div>

        {/* 右上角悬停快捷按钮 */}
        <div
          className={[
            'absolute top-2 right-2 flex items-center gap-1 z-20 transition-opacity duration-150',
            hovered ? 'opacity-100' : 'opacity-0 pointer-events-none',
          ].join(' ')}
        >
          <button
            type="button"
            title="空格 QuickLook 预览"
            onClick={(e) => {
              e.stopPropagation();
              openQuickLook(item, list);
            }}
            className="w-7 h-7 rounded-lg bg-black/65 backdrop-blur-md border border-white/20 text-white hover:text-[var(--ink)] flex items-center justify-center cursor-pointer"
          >
            <Eye className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            title="立即播放"
            onClick={(e) => {
              e.stopPropagation();
              navigate(`/play/${item.id}`);
            }}
            className="w-7 h-7 rounded-lg cta-gem flex items-center justify-center cursor-pointer"
          >
            <Play className="w-3.5 h-3.5 fill-current" />
          </button>
          {onQuickFav ? (
            <button
              type="button"
              title="收藏 (F)"
              onClick={(e) => {
                e.stopPropagation();
                onQuickFav(item);
              }}
              className="w-7 h-7 rounded-lg bg-black/65 backdrop-blur-md border border-white/20 text-white hover:text-[var(--ink)] flex items-center justify-center cursor-pointer"
            >
              <Heart className={`w-3.5 h-3.5 ${item.favorite ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
            </button>
          ) : null}
        </div>

        {/* 左下角番号 + 右下角评分 / 擦洗时间戳 */}
        <div className="absolute inset-x-2 bottom-2 flex items-center justify-between gap-2 z-10">
          <span className="text-[11px] font-bold tracking-wide text-white pill-shadow-text truncate tabular-nums">
            {item.number}
          </span>
          {scrubTimeSec !== null ? (
            <span className="px-1.5 py-0.5 rounded bg-[var(--accent)] text-[var(--on-accent)] text-[10px] font-bold tabular-nums">
              {formatTime(scrubTimeSec)}
            </span>
          ) : (item.my_rating || 0) > 0 ? (
            <span className="inline-flex items-center gap-0.5 text-[11px] font-semibold text-[var(--gold)] pill-shadow-text tabular-nums">
              <Star className="w-3 h-3 fill-current" />
              {item.my_rating}
            </span>
          ) : (item.score || 0) > 0 ? (
            <span className="text-[11px] font-semibold text-white/85 pill-shadow-text tabular-nums">
              {item.score?.toFixed(1)}
            </span>
          ) : null}
        </div>

        {/* 悬停擦洗进度指示条 */}
        {scrubTimeSec !== null && frameCount > 1 ? (
          scrubData?.kind === 'sprite' ? (
            <div className="absolute inset-x-0 bottom-0 h-1 bg-black/60 z-20">
              <div
                className="h-full bg-[var(--accent-2)]"
                style={{ width: `${Math.round(scrubRatio * 100)}%` }}
              />
            </div>
          ) : (
            <div className="absolute inset-x-0 bottom-0 h-1 bg-black/50 flex gap-0.5 px-0.5 z-20">
              {Array.from({ length: frameCount }).map((_, idx) => (
                <div
                  key={idx}
                  className="flex-1 h-full rounded-full transition-colors"
                  style={{
                    background: idx === frameIndex ? 'var(--accent-2)' : 'rgba(255,255,255,0.25)',
                  }}
                />
              ))}
            </div>
          )
        ) : progress > 0 ? (
          <div className="absolute inset-x-0 bottom-0 h-1 bg-black/55 z-20">
            <div
              className="h-full rounded-r-full"
              style={{
                width: `${progress}%`,
                background: 'linear-gradient(90deg, var(--accent), var(--accent-2))',
              }}
            />
          </div>
        ) : null}
      </div>

      {/* 标题与副信息（统一由 /api/v1/user/preferences card_title_fields 模板实时渲染） */}
      <div className="mt-2 px-0.5 space-y-0.5">
        <div
          title={formatDisplayTitle(item, cardTitleFields)}
          className="text-[13px] font-medium text-[var(--text-primary)] line-clamp-2 leading-snug group-hover:text-[var(--ink)] transition-colors"
        >
          {formatDisplayTitle(item, cardTitleFields)}
        </div>
        <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-dim)]">
          <span className="truncate">
            {(item.actors && item.actors.length > 0 ? item.actors.slice(0, 2).join(' · ') : item.studio) || '—'}
          </span>
          {(item.release_date || item.release) ? (
            <span className="shrink-0 tabular-nums text-[var(--text-faint)]">
              {(item.release_date || item.release || '').slice(0, 4)}
            </span>
          ) : null}
        </div>
        {showReason && item.reason_text ? (
          <div className="mt-1 pl-2 border-l-2 border-[var(--gold)] text-[11px] text-[var(--gold)]/95 line-clamp-2 leading-snug">
            {item.reason_text}
          </div>
        ) : null}
      </div>
    </div>
  );
};
