import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { Film, Maximize2, Pause, Play, Volume2, VolumeX, X } from 'lucide-react';
import { formatTime } from '@/adapters/player';
import { transport } from '@/adapters/transport';
import { reportHistory } from '@/api/client';
import { useApp } from '@/state/appStore';
import type { MiniPlayerState } from '@/types/amane';

const VIEWPORT_MARGIN = 8;

function resolveInitialVolume(v?: number): number {
  return typeof v === 'number' && Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : 0.9;
}

function resolveInitialRate(r?: number): number {
  return typeof r === 'number' && Number.isFinite(r) && r > 0 ? r : 1;
}

interface MiniPlayerCardProps {
  miniPlayer: MiniPlayerState;
  setMiniPlayer: React.Dispatch<React.SetStateAction<MiniPlayerState | null>>;
}

const MiniPlayerCard: React.FC<MiniPlayerCardProps> = ({ miniPlayer, setMiniPlayer }) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const cardRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const [playing, setPlaying] = useState(() => !miniPlayer.paused);
  const [muted, setMuted] = useState(() => Boolean(miniPlayer.muted));
  const [nowSec, setNowSec] = useState(() => miniPlayer.currentTime || 0);
  const [posterBroken, setPosterBroken] = useState(false);
  const [pos, setPos] = useState({ x: 0, y: 0 });

  const posRef = useRef(pos);
  posRef.current = pos;
  const mutedRef = useRef(muted);
  mutedRef.current = muted;
  const nowSecRef = useRef(nowSec);
  nowSecRef.current = nowSec;
  const miniPlayerRef = useRef(miniPlayer);
  miniPlayerRef.current = miniPlayer;
  const lastReportedSigRef = useRef('');
  const dragRef = useRef<{ sx: number; sy: number; ox: number; oy: number } | null>(null);

  const clampPos = useCallback((nx: number, ny: number) => {
    const card = cardRef.current;
    if (!card) return { x: nx, y: ny };
    const rect = card.getBoundingClientRect();
    const cur = posRef.current;
    const baseLeft = rect.left - cur.x;
    const baseTop = rect.top - cur.y;
    const minX = VIEWPORT_MARGIN - baseLeft;
    const maxX = window.innerWidth - VIEWPORT_MARGIN - rect.width - baseLeft;
    const minY = VIEWPORT_MARGIN - baseTop;
    const maxY = window.innerHeight - VIEWPORT_MARGIN - rect.height - baseTop;
    const clampedX = minX <= maxX ? Math.max(minX, Math.min(maxX, nx)) : maxX;
    const clampedY = minY <= maxY ? Math.max(minY, Math.min(maxY, ny)) : maxY;
    return { x: clampedX, y: clampedY };
  }, []);

  const persistProgress = useCallback(
    (finished: boolean, keepalive: boolean, overridePos?: number, overrideDur?: number) => {
      const mp = miniPlayerRef.current;
      if (!mp.metaId || transport.isDemoMode()) return;
      const v = videoRef.current;
      const rawPos =
        overridePos ??
        (v && Number.isFinite(v.currentTime) && (v.readyState >= 1 || v.currentTime > 0)
          ? v.currentTime
          : nowSecRef.current);
      const rawDur =
        overrideDur ??
        (v && Number.isFinite(v.duration) && v.duration > 0 ? v.duration : mp.duration);
      const safePos = Number.isFinite(rawPos) ? rawPos : 0;
      const safeDur = Number.isFinite(rawDur) && rawDur > 0 ? rawDur : 0;
      if (!(safePos > 5 || finished)) return;
      const sig = `${mp.metaId}|${mp.fileKey || ''}|${Math.floor(safePos)}|${finished ? 1 : 0}`;
      if (keepalive && lastReportedSigRef.current === sig) return;
      if (keepalive) lastReportedSigRef.current = sig;
      void reportHistory(mp.metaId, safePos, safeDur, finished, {
        fileKey: mp.fileKey || undefined,
        keepalive,
        clientTsMs: Date.now(),
      }).then((saved) => {
        if (!saved) return;
        void qc.invalidateQueries({ queryKey: ['item', mp.metaId] });
        void qc.invalidateQueries({ queryKey: ['home'] });
        void qc.invalidateQueries({ queryKey: ['history'] });
      });
    },
    [qc],
  );

  // Sync mute, volume, playbackRate, paused & currentTime on mount or prop update
  useEffect(() => {
    const initMuted = Boolean(miniPlayer.muted);
    const initPaused = Boolean(miniPlayer.paused);
    const initVol = resolveInitialVolume(miniPlayer.volume);
    const initRate = resolveInitialRate(miniPlayer.playbackRate);
    const initTime = miniPlayer.currentTime || 0;
    nowSecRef.current = initTime;
    mutedRef.current = initMuted;
    lastReportedSigRef.current = '';
    setNowSec(initTime);
    setMuted(initMuted);
    setPlaying(!initPaused);
    setPosterBroken(false);
    const v = videoRef.current;
    if (v) {
      v.muted = initMuted;
      v.volume = initVol;
      v.playbackRate = initRate;
      if (initPaused && !v.paused) v.pause();
    }
  }, [miniPlayer]);

  // Periodic watch history persistence + pagehide / unmount flush while mini-player is mounted
  useEffect(() => {
    const timer = window.setInterval(() => {
      const v = videoRef.current;
      if (!v || v.paused || v.ended) return;
      persistProgress(false, false);
    }, 15000);
    const onPageHide = () => {
      persistProgress(false, true);
    };
    window.addEventListener('pagehide', onPageHide);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('pagehide', onPageHide);
      persistProgress(false, true);
    };
  }, [miniPlayer.metaId, miniPlayer.fileKey, persistProgress]);

  // Re-clamp floating position when viewport resizes
  useEffect(() => {
    const onResize = () => {
      setPos((prev) => clampPos(prev.x, prev.y));
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [clampPos]);

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest('button')) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragRef.current = { sx: e.clientX, sy: e.clientY, ox: pos.x, oy: pos.y };
  };

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current) return;
    const nextX = dragRef.current.ox + (e.clientX - dragRef.current.sx);
    const nextY = dragRef.current.oy + (e.clientY - dragRef.current.sy);
    setPos(clampPos(nextX, nextY));
  };

  const onPointerUp = () => {
    dragRef.current = null;
  };

  const closeMini = () => {
    persistProgress(false, true);
    setMiniPlayer(null);
  };

  const expandBack = () => {
    const v = videoRef.current;
    const liveTime = v && Number.isFinite(v.currentTime) ? v.currentTime : nowSec;
    const t = Math.floor(liveTime);
    const liveMuted = v ? v.muted : muted;
    const liveVolume = v && Number.isFinite(v.volume) ? v.volume : resolveInitialVolume(miniPlayer.volume);
    const liveRate =
      v && Number.isFinite(v.playbackRate) && v.playbackRate > 0
        ? v.playbackRate
        : resolveInitialRate(miniPlayer.playbackRate);
    persistProgress(false, true, liveTime);
    const key = miniPlayer.fileKey ? `&key=${encodeURIComponent(miniPlayer.fileKey)}` : '';
    const mid = miniPlayer.metaId;
    setMiniPlayer(null);
    navigate(`/play/${mid}?t=${t}${key}`, {
      state: {
        miniHandoff: {
          muted: liveMuted,
          volume: liveVolume,
          rate: liveRate,
        },
      },
    });
  };

  return (
    <div
      ref={cardRef}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      style={{ transform: `translate3d(${pos.x}px, ${pos.y}px, 0)` }}
      className="fixed bottom-20 md:bottom-6 right-5 z-40 w-[300px] rounded-2xl overflow-hidden glass-bar edge-light shadow-[0_20px_50px_rgba(0,0,0,0.75)] cursor-grab active:cursor-grabbing select-none"
    >
      <div className="relative aspect-video bg-black">
        {miniPlayer.streamUrl ? (
          <video
            ref={videoRef}
            src={miniPlayer.streamUrl}
            muted={muted}
            autoPlay={!miniPlayer.paused}
            playsInline
            onLoadedMetadata={(e) => {
              const v = e.currentTarget;
              v.muted = mutedRef.current;
              v.volume = resolveInitialVolume(miniPlayer.volume);
              v.playbackRate = resolveInitialRate(miniPlayer.playbackRate);
              if (miniPlayer.currentTime > 0) v.currentTime = miniPlayer.currentTime;
              if (miniPlayer.paused) {
                v.pause();
                setPlaying(false);
              }
            }}
            onTimeUpdate={(e) => {
              nowSecRef.current = e.currentTarget.currentTime;
              setNowSec(e.currentTarget.currentTime);
            }}
            onVolumeChange={(e) => {
              mutedRef.current = e.currentTarget.muted;
              setMuted(e.currentTarget.muted);
            }}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onEnded={(e) => {
              const v = e.currentTarget;
              setPlaying(false);
              const finalDur = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : miniPlayer.duration;
              const finalPos = finalDur > 0 ? finalDur : v.currentTime;
              persistProgress(true, true, finalPos, finalDur);
            }}
            className="w-full h-full object-contain"
          />
        ) : miniPlayer.poster && !posterBroken ? (
          <img
            src={transport.resolveMediaUrl(miniPlayer.poster)}
            alt={miniPlayer.title}
            onError={() => setPosterBroken(true)}
            className="w-full h-full object-cover opacity-80"
          />
        ) : (
          <div className="w-full h-full flex flex-col items-center justify-center gap-1.5 bg-[#121017] text-white/45">
            <Film className="w-7 h-7" />
            <span className="text-[11px] font-medium tabular-nums">{miniPlayer.number}</span>
          </div>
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
            onClick={closeMini}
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
            onClick={() => {
              const nextMuted = !muted;
              mutedRef.current = nextMuted;
              setMuted(nextMuted);
              if (videoRef.current) videoRef.current.muted = nextMuted;
            }}
            className="w-7 h-7 rounded-full bg-white/10 hover:bg-white/20 text-white flex items-center justify-center cursor-pointer"
          >
            {muted ? <VolumeX className="w-3.5 h-3.5" /> : <Volume2 className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>
    </div>
  );
};

/**
 * 应用内悬浮迷你小窗（类 Infuse / 鸿蒙端应用内小窗）
 * 从播放页点「迷你小窗」后跨页面持续播放，支持拖动定位、静音、暂停、进度持久化与一键回全屏续播
 */
export const MiniPlayerBar: React.FC = () => {
  const { miniPlayer, setMiniPlayer } = useApp();
  const location = useLocation();
  useEffect(() => {
    if (location.pathname.startsWith('/shorts') && miniPlayer && !miniPlayer.paused) {
      setMiniPlayer((prev) => (prev && !prev.paused ? { ...prev, paused: true } : prev));
    }
  }, [location.pathname, miniPlayer, setMiniPlayer]);
  if (!miniPlayer || location.pathname.startsWith('/play/') || location.pathname.startsWith('/shorts')) return null;
  return (
    <MiniPlayerCard
      key={`${miniPlayer.metaId}:${miniPlayer.fileKey || ''}`}
      miniPlayer={miniPlayer}
      setMiniPlayer={setMiniPlayer}
    />
  );
};
