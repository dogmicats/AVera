import React, { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Maximize2, Pause, Play, Volume2, VolumeX, X } from 'lucide-react';
import { formatTime } from '@/adapters/player';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';

/**
 * 应用内悬浮迷你小窗（类 Infuse / 鸿蒙端应用内小窗）
 * 从播放页点「迷你小窗」后跨页面持续播放，支持拖动定位、静音、暂停与一键回全屏续播
 */
export const MiniPlayerBar: React.FC = () => {
  const { miniPlayer, setMiniPlayer } = useApp();
  const navigate = useNavigate();
  const location = useLocation();
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const [playing, setPlaying] = useState(true);
  const [muted, setMuted] = useState(false);
  const [nowSec, setNowSec] = useState(miniPlayer?.currentTime || 0);
  const [pos, setPos] = useState({ x: 0, y: 0 });
  const dragRef = useRef<{ sx: number; sy: number; ox: number; oy: number } | null>(null);

  useEffect(() => {
    if (miniPlayer) setNowSec(miniPlayer.currentTime);
  }, [miniPlayer]);

  // 回到播放页时自动隐藏迷你窗
  if (!miniPlayer || location.pathname.startsWith('/play/')) return null;

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('button')) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragRef.current = { sx: e.clientX, sy: e.clientY, ox: pos.x, oy: pos.y };
  };

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current) return;
    setPos({
      x: dragRef.current.ox + (e.clientX - dragRef.current.sx),
      y: dragRef.current.oy + (e.clientY - dragRef.current.sy),
    });
  };

  const onPointerUp = () => {
    dragRef.current = null;
  };

  const expandBack = () => {
    const t = Math.floor(videoRef.current?.currentTime ?? nowSec);
    const key = miniPlayer.fileKey ? `&key=${encodeURIComponent(miniPlayer.fileKey)}` : '';
    const mid = miniPlayer.metaId;
    setMiniPlayer(null);
    navigate(`/play/${mid}?t=${t}${key}`);
  };

  return (
    <div
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      style={{ transform: `translate3d(${pos.x}px, ${pos.y}px, 0)` }}
      className="fixed bottom-20 md:bottom-6 right-5 z-40 w-[300px] rounded-2xl overflow-hidden glass-bar edge-light shadow-[0_20px_50px_rgba(0,0,0,0.75)] cursor-grab active:cursor-grabbing select-none"
    >
      <div className="relative aspect-video bg-black">
        {miniPlayer.streamUrl ? (
          <video
            ref={videoRef}
            src={miniPlayer.streamUrl}
            muted={muted}
            autoPlay
            playsInline
            onLoadedMetadata={(e) => {
              if (miniPlayer.currentTime > 0) e.currentTarget.currentTime = miniPlayer.currentTime;
            }}
            onTimeUpdate={(e) => setNowSec(e.currentTarget.currentTime)}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            className="w-full h-full object-contain"
          />
        ) : (
          <img
            src={transport.resolveMediaUrl(miniPlayer.poster)}
            alt={miniPlayer.title}
            className="w-full h-full object-cover opacity-80"
          />
        )}

        <div className="absolute top-2 right-2 flex items-center gap-1">
          <button
            type="button"
            title="回到全屏播放"
            onClick={expandBack}
            className="w-7 h-7 rounded-full bg-black/70 text-white hover:text-[var(--ink)] flex items-center justify-center cursor-pointer"
          >
            <Maximize2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            title="关闭小窗"
            onClick={() => setMiniPlayer(null)}
            className="w-7 h-7 rounded-full bg-black/70 text-white hover:text-[var(--danger)] flex items-center justify-center cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      <div className="px-3 py-2 flex items-center justify-between gap-2 bg-[#121017]/95">
        <div className="min-w-0">
          <div className="text-[11px] font-bold text-[var(--ink)] tabular-nums truncate">
            {miniPlayer.number} · {formatTime(nowSec)}
          </div>
          <div className="text-xs text-white/90 truncate">{miniPlayer.title}</div>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => {
              const v = videoRef.current;
              if (!v) return;
              if (v.paused) void v.play().catch(() => {});
              else v.pause();
            }}
            className="w-7 h-7 rounded-full bg-white/10 hover:bg-white/20 text-white flex items-center justify-center cursor-pointer"
          >
            {playing ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5 fill-current" />}
          </button>
          <button
            type="button"
            onClick={() => setMuted((m) => !m)}
            className="w-7 h-7 rounded-full bg-white/10 hover:bg-white/20 text-white flex items-center justify-center cursor-pointer"
          >
            {muted ? <VolumeX className="w-3.5 h-3.5" /> : <Volume2 className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>
    </div>
  );
};
