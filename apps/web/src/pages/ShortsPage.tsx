import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Flame,
  Heart,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatTime } from '@/adapters/player';
import { fetchShorts } from '@/api/client';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, GlassIconButton } from '@/components/ui/GlassKit';

const LIKED_KEY = 'amane.web.shorts.liked';
export const LIKED_SHORTS_META_KEY = 'avera.web.shorts.liked.v2';

export interface LikedShortRecord {
  meta_id: number;
  number: string;
  title: string;
  poster?: string;
  start: number;
  dur: number;
  liked_at: string;
}

export const ShortsPage: React.FC = () => {
  const navigate = useNavigate();
  const [index, setIndex] = useState(0);
  const [muted, setMuted] = useState(true);
  const [likedIds, setLikedIds] = useState<number[]>(() => {
    try {
      return JSON.parse(localStorage.getItem(LIKED_KEY) || '[]') as number[];
    } catch {
      return [];
    }
  });

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const { data: items = [], isLoading } = useQuery({
    queryKey: ['shorts'],
    queryFn: () => fetchShorts(24),
  });

  const current = items[index];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'ArrowDown' || e.key === 'j') {
        e.preventDefault();
        setIndex((i) => Math.min(items.length - 1, i + 1));
      } else if (e.key === 'ArrowUp' || e.key === 'k') {
        e.preventDefault();
        setIndex((i) => Math.max(0, i - 1));
      } else if (e.key === 'm') {
        setMuted((v) => !v);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [items.length]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v || !current || transport.isDemoMode()) return;
    const onLoaded = () => {
      if (current.start > 0) v.currentTime = current.start;
      void v.play().catch(() => {});
    };
    const onTime = () => {
      if (current.dur > 0 && v.currentTime >= current.start + current.dur) {
        setIndex((i) => (i + 1 < items.length ? i + 1 : 0));
      }
    };
    v.addEventListener('loadedmetadata', onLoaded);
    v.addEventListener('timeupdate', onTime);
    return () => {
      v.removeEventListener('loadedmetadata', onLoaded);
      v.removeEventListener('timeupdate', onTime);
    };
  }, [current, items.length]);

  const toggleLike = (mid: number) => {
    setLikedIds((prev) => {
      const removing = prev.includes(mid);
      const next = removing ? prev.filter((x) => x !== mid) : [...prev, mid];
      try {
        localStorage.setItem(LIKED_KEY, JSON.stringify(next));
        const rawMeta = JSON.parse(localStorage.getItem(LIKED_SHORTS_META_KEY) || '[]') as LikedShortRecord[];
        const filtered = Array.isArray(rawMeta) ? rawMeta.filter((r) => r.meta_id !== mid) : [];
        if (!removing && current && current.meta_id === mid) {
          filtered.unshift({
            meta_id: mid,
            number: current.number,
            title: current.title,
            poster: current.thumb || current.poster,
            start: current.start,
            dur: current.dur,
            liked_at: new Date().toISOString(),
          });
        }
        localStorage.setItem(LIKED_SHORTS_META_KEY, JSON.stringify(filtered.slice(0, 120)));
      } catch {
        // ignore
      }
      return next;
    });
  };

  if (!isLoading && items.length === 0) {
    return (
      <EmptyGlassState
        icon={<Flame className="w-6 h-6" />}
        title="暂时没得刷"
        desc="服务端正在后台分析本地盘高光片段，稍候再来即可上下切换刷片"
      />
    );
  }

  const liked = current ? likedIds.includes(current.meta_id) : false;
  const posterUrl = transport.resolveMediaUrl(current?.thumb || current?.poster);
  const streamUrl = current && !transport.isDemoMode() ? transport.resolvePlayUrl(current.meta_id, current.file_key) : '';

  return (
    <div className="relative h-[calc(100vh-110px)] min-h-[540px] flex items-center justify-center">
      <AmbientBackdrop
        dominant={current?.palette?.dominant}
        secondary={current?.palette?.secondary}
      />

      {current ? (
        <div className="relative w-full max-w-[440px] h-full max-h-[760px] rounded-[28px] overflow-hidden border border-[var(--stroke-hi)] shadow-[0_28px_80px_rgba(0,0,0,0.75)] bg-black">
          {/* 模糊封面氛围底 */}
          {posterUrl ? (
            <img
              src={posterUrl}
              alt=""
              className="absolute inset-0 w-full h-full object-cover blur-2xl scale-125 opacity-50"
            />
          ) : null}

          {/* 媒体层 */}
          {streamUrl ? (
            <video
              key={`${current.meta_id}-${current.start}`}
              ref={videoRef}
              src={streamUrl}
              muted={muted}
              playsInline
              autoPlay
              className="relative z-10 w-full h-full object-contain"
            />
          ) : (
            <div className="relative z-10 w-full h-full flex items-center justify-center p-4">
              <img
                src={posterUrl}
                alt={current.title}
                className="w-full rounded-2xl shadow-2xl object-cover aspect-video"
              />
            </div>
          )}

          {/* 底部暗角 + 字幕台词 + 片名信息 */}
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-56 bg-gradient-to-t from-black/95 via-black/55 to-transparent z-20" />

          <div className="absolute left-4 right-16 bottom-5 z-30 space-y-2">
            {current.cues && current.cues.length > 0 ? (
              <div className="px-3 py-1.5 rounded-xl bg-black/55 backdrop-blur-md border border-white/15 text-xs text-[var(--gold)]">
                {current.cues[0].t}
              </div>
            ) : null}

            <div className="flex items-center gap-2">
              <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                {current.number}
              </span>
              <span className="text-[11px] text-white/80 tabular-nums">
                从 {formatTime(current.start)} 起 · {current.dur}s
              </span>
            </div>

            <div className="text-sm font-semibold text-white line-clamp-2 pill-shadow-text">
              {current.title}
            </div>

            <div className="flex items-center gap-2 pt-1">
              <GlassCapsule
                size="sm"
                onClick={() => navigate(`/play/${current.meta_id}?t=${Math.floor(current.start)}`)}
              >
                <ExternalLink className="w-3 h-3" /> 接着看正片
              </GlassCapsule>
              <GlassCapsule size="sm" onClick={() => navigate(`/item/${current.meta_id}`)}>
                详情页
              </GlassCapsule>
            </div>
          </div>

          {/* 右侧液态玻璃悬浮操作列（与鸿蒙端 ShortsView 1:1 对齐） */}
          <div className="absolute right-3 bottom-6 z-30 flex flex-col items-center gap-3">
            {current.actor_img ? (
              <button
                type="button"
                title={current.actor}
                onClick={() => current.actor_id && navigate(`/actors/${current.actor_id}`)}
                className="w-11 h-11 rounded-full overflow-hidden border-2 border-[var(--accent-2)] shadow-lg cursor-pointer"
              >
                <img src={transport.resolveMediaUrl(current.actor_img)} alt={current.actor} className="w-full h-full object-cover" />
              </button>
            ) : null}

            <GlassIconButton
              round
              active={liked}
              title="本机点赞"
              onClick={() => toggleLike(current.meta_id)}
              className="!w-11 !h-11"
            >
              <Heart className={`w-5 h-5 ${liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
            </GlassIconButton>

            <GlassIconButton
              round
              title={muted ? '开启声音 (M)' : '静音 (M)'}
              onClick={() => setMuted((v) => !v)}
              className="!w-11 !h-11"
            >
              {muted ? <VolumeX className="w-5 h-5" /> : <Volume2 className="w-5 h-5" />}
            </GlassIconButton>

            <div className="flex flex-col gap-1.5 pt-2">
              <GlassIconButton
                round
                title="上一条 (↑)"
                disabled={index === 0}
                onClick={() => setIndex((i) => Math.max(0, i - 1))}
              >
                <ChevronUp className="w-4 h-4" />
              </GlassIconButton>
              <GlassIconButton
                round
                title="下一条 (↓)"
                disabled={index >= items.length - 1}
                onClick={() => setIndex((i) => Math.min(items.length - 1, i + 1))}
              >
                <ChevronDown className="w-4 h-4" />
              </GlassIconButton>
            </div>

            <div className="text-[11px] text-white/70 tabular-nums">
              {index + 1}/{items.length}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};
