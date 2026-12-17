import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApp } from '@/state/appStore';
import { useLocation, useNavigationType, useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Flame,
  Heart,
  Pause,
  Play,
  RefreshCw,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatTime } from '@/adapters/player';
import { fetchShorts, sendShortsFeedback } from '@/api/client';
import { AmbientBackdrop, EmptyGlassState, GlassCapsule, GlassIconButton } from '@/components/ui/GlassKit';
import { LIKED_SHORTS_META_KEY, useScopedShortLikes, type LikedShortRecord } from '@/state/shortLikes';
import type { ShortsItem } from '@/types/amane';

export { LIKED_SHORTS_META_KEY, type LikedShortRecord };

export const ShortsPage: React.FC = () => {
  const navigate = useNavigate();
  const { isLiked, toggleLikeShort, linkReceipt, scope } = useScopedShortLikes();
  const { pushToast } = useApp();
  const location = useLocation();
  const navigationType = useNavigationType();
  const cache = useQueryClient();
  const key = scope?.storageKey;
  const [saved] = useState(() => navigationType === 'POP'
    ? cache.getQueryData<{batch: number; index: number}>(['reel-return', key, location.key]) : undefined);
  const [batchSeed, setBatchSeed] = useState(saved?.batch ?? 0);
  const [index, setIndex] = useState(saved?.index ?? 0);
  const advanced = useRef(false);
  const warned = useRef(false);
  const feedbackFailed = useCallback(() => {
    if (!warned.current) pushToast('推荐反馈未送达，仍可继续浏览。', 'info');
    warned.current = true;
  }, [pushToast]);
  const [muted, setMuted] = useState(true);
  const [paused, setPaused] = useState(false);
  const [clipElapsedSec, setClipElapsedSec] = useState(0);
  const [heartBurst, setHeartBurst] = useState(false);
  const [actorImgFailed, setActorImgFailed] = useState<Record<number, boolean>>({});


  const videoRef = useRef<HTMLVideoElement | null>(null);
  const enteredAtRef = useRef<number>(Date.now());
  const lastWheelAtRef = useRef<number>(0);
  const clickTimerRef = useRef<number | null>(null);
  const burstTimerRef = useRef<number | null>(null);

  const { data: items = [], isLoading, isFetching, isError, refetch } = useQuery({
    queryKey: ['shorts', key, location.key, batchSeed],
    staleTime: Infinity,
    queryFn: () => fetchShorts(24),
  });

  const current = items[index];
  React.useLayoutEffect(() => {
    if (current) cache.setQueryData(['reel-return', key, location.key], { batch: batchSeed, index });
    else if (items.length && index >= items.length) setIndex(0);
  }, [current, index, items.length, batchSeed, cache, key, location.key]);

  const reportSkipIfFast = useCallback(() => {
    if (!current) return;
    const ck = current.canonical_key || current.number;
    const watchMs = Math.max(0, Date.now() - enteredAtRef.current);
    if (ck && watchMs < 3000) {
      void sendShortsFeedback({
        canonical_key: ck,
        event: 'skip_fast',
        watch_ms: watchMs,
        heat_level: current.wave_slot || 'mid',
      }).catch(feedbackFailed);
    }
  }, [current, feedbackFailed]);

  const goNext = useCallback(
    (fromComplete = false) => {
      if (!items.length || advanced.current) return;
      advanced.current = true;
      if (!fromComplete) reportSkipIfFast();
      if (index + 1 < items.length) {
        setIndex((i) => i + 1);
      } else {
        setIndex(0);
        setBatchSeed((s) => s + 1);
      }
    },
    [index, items.length, reportSkipIfFast],
  );

  const goPrev = useCallback(() => {
    reportSkipIfFast();
    setIndex((i) => Math.max(0, i - 1));
  }, [reportSkipIfFast]);

  useEffect(() => {
    advanced.current = false;
    enteredAtRef.current = Date.now();
    setClipElapsedSec(0);
    setPaused(false);
  }, [current?.meta_id, current?.file_key, current?.start, batchSeed, index]);

  useEffect(() => {
    if (!current) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.key === 'ArrowDown' || e.key === 'j') {
        e.preventDefault();
        goNext(false);
      } else if (e.key === 'ArrowUp' || e.key === 'k') {
        e.preventDefault();
        goPrev();
      } else if (e.key === 'm') {
        setMuted((v) => !v);
      } else if (e.key === ' ') {
        e.preventDefault();
        const v = videoRef.current;
        if (!v) return;
        if (v.paused) {
          void v.play().catch(() => {});
          setPaused(false);
        } else {
          v.pause();
          setPaused(true);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [goNext, goPrev, current]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v || !current || transport.isDemoMode()) return;
    const onLoaded = () => {
      if (current.start > 0) v.currentTime = current.start;
      void v.play().catch(() => {});
    };
    const onTime = () => {
      const rel = Math.max(0, v.currentTime - current.start);
      setClipElapsedSec(rel);
      if (!advanced.current && current.dur > 0 && v.currentTime >= current.start + current.dur) {
        const ck = current.canonical_key || current.number;
        if (ck) {
          void sendShortsFeedback({
            canonical_key: ck,
            event: 'complete',
            watch_ms: Math.round(current.dur * 1000),
            heat_level: current.wave_slot || 'mid',
          }).catch(feedbackFailed);
        }
        goNext(true);
      }
    };
    v.addEventListener('loadedmetadata', onLoaded);
    v.addEventListener('timeupdate', onTime);
    return () => {
      v.removeEventListener('loadedmetadata', onLoaded);
      v.removeEventListener('timeupdate', onTime);
    };
  }, [current, goNext, feedbackFailed]);

  const toggleLike = useCallback(
    (item: ShortsItem, forceLike = false) => {
      const { liked: nowLiked, changed, stamp } = toggleLikeShort(item, forceLike);
      if (changed && nowLiked) {
        const ck = item.canonical_key || item.number;
        if (ck) {
          void sendShortsFeedback({
            canonical_key: ck,
            event: 'like',
            watch_ms: Math.max(0, Date.now() - enteredAtRef.current),
            heat_level: item.wave_slot || 'mid',
          }).then((id) => { if (stamp) linkReceipt(item, stamp, id); })
            .catch(() => pushToast('已保存在本机，推荐反馈未送达。', 'info'));
        }
      }
    },
    [toggleLikeShort, linkReceipt, pushToast],
  );

  const activeCueText = useMemo(() => {
    if (!current || current.hardsub || !current.cues || current.cues.length === 0) return '';
    const relMs = clipElapsedSec * 1000;
    const hit = current.cues.find((c) => relMs >= c.s && relMs <= c.e);
    return hit ? hit.t : '';
  }, [current, clipElapsedSec]);

  const touchStartYRef = useRef<number | null>(null);
  const [videoWaiting, setVideoWaiting] = useState(false);
  const [videoFailed, setVideoFailed] = useState(false);

  useEffect(() => {
    setVideoWaiting(false);
    setVideoFailed(false);
  }, [current?.meta_id, current?.start, batchSeed]);

  useEffect(() => {
    return () => {
      if (clickTimerRef.current) window.clearTimeout(clickTimerRef.current);
      if (burstTimerRef.current) window.clearTimeout(burstTimerRef.current);
    };
  }, []);

  if (!isLoading && items.length === 0) {
    const btnCls = 'inline-flex items-center gap-1.5 rounded-full border border-[var(--stroke)] bg-[var(--card)] px-4 py-2 text-sm text-inherit hover:bg-[var(--soft)] disabled:opacity-50 cursor-pointer';
    return (
      <div className="flex min-h-[60vh] flex-col items-center justify-center gap-4 px-4">
        <EmptyGlassState
          icon={<Flame className="w-6 h-6" />}
          title={isError ? '加载失败' : '暂时没得刷'}
          desc={isError ? '未能获取刷一刷内容，请重试或前往片库查看' : '当前暂无可刷的高光片段，可先前往片库查看'}
        />
        <div className="flex items-center gap-3">
          {isError && (
            <button type="button" className={btnCls} disabled={isFetching} onClick={() => { void refetch(); }}>
              <RefreshCw className={`w-4 h-4 ${isFetching ? 'animate-spin' : ''}`} />
              <span>{isFetching ? '重试中...' : '重试'}</span>
            </button>
          )}
          <button type="button" className={btnCls} onClick={() => { navigate('/library'); }}>
            <ExternalLink className="w-4 h-4" />
            <span>去片库</span>
          </button>
        </div>
      </div>
    );
  }

  const liked = current ? isLiked(current) : false;
  const posterUrl = transport.resolveMediaUrl(current?.cover || current?.thumb || current?.poster);
  const rawSignedStream = current
    ? current.play_direct || current.play_remux || transport.resolvePlayUrl(current.meta_id, current.file_key)
    : '';
  const streamUrl = current && !transport.isDemoMode() ? transport.resolveMediaUrl(rawSignedStream) : '';
  const durMax = Math.max(1, current?.dur || 25);
  const curProgress = Math.min(durMax, clipElapsedSec);

  const handleCanvasClick = () => {
    if (!current) return;
    if (clickTimerRef.current) {
      window.clearTimeout(clickTimerRef.current);
      clickTimerRef.current = null;
      // Double-click: like + heart burst
      toggleLike(current, true);
      setHeartBurst(true);
      if (burstTimerRef.current) window.clearTimeout(burstTimerRef.current);
      burstTimerRef.current = window.setTimeout(() => setHeartBurst(false), 680);
      return;
    }
    clickTimerRef.current = window.setTimeout(() => {
      clickTimerRef.current = null;
      const v = videoRef.current;
      if (!v) return;
      if (v.paused) {
        void v.play().catch(() => {});
        setPaused(false);
      } else {
        v.pause();
        setPaused(true);
      }
    }, 220);
  };

  const handleWheel: React.WheelEventHandler<HTMLDivElement> = (e) => {
    const now = Date.now();
    if (now - lastWheelAtRef.current < 420 || Math.abs(e.deltaY) < 28) return;
    lastWheelAtRef.current = now;
    if (e.deltaY > 0) goNext(false);
    else goPrev();
  };

  const handleTouchStart: React.TouchEventHandler<HTMLDivElement> = (e) => {
    if (e.touches.length !== 1) return;
    touchStartYRef.current = e.touches[0].clientY;
  };

  const handleTouchEnd: React.TouchEventHandler<HTMLDivElement> = (e) => {
    if (touchStartYRef.current === null || e.changedTouches.length === 0) return;
    const dy = e.changedTouches[0].clientY - touchStartYRef.current;
    touchStartYRef.current = null;
    if (Math.abs(dy) < 48) return;
    if (dy < 0) goNext(false);
    else goPrev();
  };

  return (
    <div
      onWheel={handleWheel}
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
      className="relative h-[calc(100dvh-160px)] md:h-[calc(100vh-110px)] min-h-[460px] flex items-center justify-center touch-pan-x"
    >
      <AmbientBackdrop
        dominant={current?.palette?.dominant}
        secondary={current?.palette?.secondary}
      />

      {isLoading ? (
        <div className="w-full max-w-[440px] lg:max-w-[780px] h-full max-h-[760px] rounded-[28px] bg-white/[0.04] border border-[var(--stroke)] animate-pulse flex items-center justify-center text-xs text-[var(--text-dim)]">
          正在为你挑选高光片段…
        </div>
      ) : current ? (
        <div className="relative w-full max-w-[440px] lg:max-w-[min(780px,72vw)] h-full max-h-[760px] rounded-[28px] overflow-hidden border border-[var(--stroke-hi)] shadow-[0_28px_80px_rgba(0,0,0,0.75)] bg-black select-none">
          {/* 模糊封面氛围底 */}
          {posterUrl ? (
            <img
              src={posterUrl}
              alt=""
              className="absolute inset-0 w-full h-full object-cover blur-2xl scale-125 opacity-50"
            />
          ) : null}

          {/* 媒体层（单击暂停/继续 · 双击爱心爆发） */}
          <div onClick={handleCanvasClick} className="relative z-10 w-full h-full cursor-pointer">
            {streamUrl && !videoFailed ? (
              <video
                key={`${current.meta_id}-${current.start}-${batchSeed}`}
                ref={videoRef}
                src={streamUrl}
                muted={muted}
                playsInline
                autoPlay
                onWaiting={() => setVideoWaiting(true)}
                onCanPlay={() => setVideoWaiting(false)}
                onPlaying={() => setVideoWaiting(false)}
                onError={() => {
                  setVideoWaiting(false);
                  setVideoFailed(true);
                }}
                className="w-full h-full object-contain"
              />
            ) : (
              <div className="w-full h-full flex flex-col items-center justify-center gap-3 p-4">
                {posterUrl ? (
                  <img
                    src={posterUrl}
                    alt={current.title}
                    className="w-full max-w-xl rounded-2xl shadow-2xl object-cover aspect-video"
                  />
                ) : null}
                {videoFailed ? (
                  <div className="px-3.5 py-2 rounded-2xl bg-black/75 border border-white/15 text-xs text-white/90 flex items-center gap-3">
                    <span>当前片段暂不可播</span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        goNext(false);
                      }}
                      className="text-[var(--ink)] font-semibold hover:underline cursor-pointer"
                    >
                      切下一条 →
                    </button>
                  </div>
                ) : null}
              </div>
            )}

            {videoWaiting && !videoFailed && !paused ? (
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                <div className="px-3.5 py-1.5 rounded-full bg-black/65 backdrop-blur-md border border-white/15 text-xs text-white/90">
                  缓冲中…
                </div>
              </div>
            ) : null}

            {paused ? (
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                <div className="w-16 h-16 rounded-full bg-black/55 backdrop-blur-md border border-white/20 flex items-center justify-center">
                  <Play className="w-7 h-7 text-white fill-white ml-0.5" />
                </div>
              </div>
            ) : null}

            {heartBurst ? (
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center animate-ping">
                <Heart className="w-20 h-20 fill-[var(--accent)] text-[var(--accent)] drop-shadow-[0_0_24px_rgba(217,83,130,0.85)]" />
              </div>
            ) : null}
          </div>

          {/* 顶部进度提示 & 静音引导 & 换一批 */}
          <div className="absolute top-3 inset-x-4 z-30 flex items-center justify-between gap-2 text-[11px] text-white/80">
            <div className="flex items-center gap-1.5 min-w-0">
              <span className="px-2.5 py-0.5 rounded-full bg-black/50 backdrop-blur-md border border-white/10 tabular-nums truncate">
                {index + 1} / {items.length}
                {current.chapter_title ? ` · ${current.chapter_title}` : ''}
              </span>
              {muted ? (
                <button
                  type="button"
                  onClick={() => setMuted(false)}
                  className="px-2.5 py-0.5 rounded-full bg-black/65 hover:bg-black/80 backdrop-blur-md border border-white/20 text-white inline-flex items-center gap-1 cursor-pointer shrink-0"
                >
                  <VolumeX className="w-3 h-3 text-[var(--ink)]" /> 点击开声
                </button>
              ) : null}
            </div>
            <button
              type="button"
              onClick={() => {
                setIndex(0);
                setBatchSeed((s) => s + 1);
              }}
              className="px-2.5 py-0.5 rounded-full bg-black/50 hover:bg-black/70 backdrop-blur-md border border-white/10 inline-flex items-center gap-1 cursor-pointer"
            >
              <RefreshCw className={`w-3 h-3 ${isFetching ? 'animate-spin' : ''}`} /> 换一批
            </button>
          </div>

          {/* 底部暗角 + 实时滚动字幕 + 片段进度条 + 片名信息 */}
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-64 bg-gradient-to-t from-black/95 via-black/60 to-transparent z-20" />

          <div className="absolute left-4 right-16 bottom-5 z-30 space-y-2">
            {activeCueText ? (
              <div className="px-3 py-1.5 rounded-xl bg-black/65 backdrop-blur-md border border-white/15 text-xs text-[var(--gold)] leading-snug">
                {activeCueText}
              </div>
            ) : null}

            <div className="flex items-center gap-2">
              <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                {current.number}
              </span>
              <span className="text-[11px] text-white/80 tabular-nums">
                原片 {formatTime(current.start + curProgress)} · {Math.floor(curProgress)}s / {Math.floor(durMax)}s
              </span>
            </div>

            <div className="text-sm font-semibold text-white line-clamp-2 pill-shadow-text">
              {current.title}
            </div>

            {/* 片段内可拖动进度滑块（扩大触控热区） */}
            <div className="py-1.5">
              <input
                type="range"
                min={0}
                max={durMax}
                step={0.2}
                value={curProgress}
                aria-label="片段进度"
                onChange={(e) => {
                  const nextRel = Number(e.target.value);
                  setClipElapsedSec(nextRel);
                  if (videoRef.current) {
                    videoRef.current.currentTime = current.start + nextRel;
                  }
                }}
                className="w-full h-1.5 accent-[var(--accent)] cursor-pointer"
              />
            </div>

            <div className="flex items-center gap-2 pt-0.5">
              <GlassCapsule
                size="sm"
                onClick={() => {
                  const ck = current.canonical_key || current.number;
                  if (ck) {
                    void sendShortsFeedback({
                      canonical_key: ck,
                      event: 'jump_full',
                      watch_ms: Math.max(0, Date.now() - enteredAtRef.current),
                      heat_level: current.wave_slot || 'mid',
                    }).catch(feedbackFailed);
                  }
                  const keyParam = current.file_key ? `&key=${encodeURIComponent(current.file_key)}` : '';
                  navigate(`/play/${current.meta_id}?t=${(current.start + curProgress).toFixed(3)}${keyParam}`);
                }}
              >
                <ExternalLink className="w-3 h-3" /> 接着看正片
              </GlassCapsule>
              <GlassCapsule size="sm" onClick={() => navigate(`/item/${current.meta_id}`)}>
                详情页
              </GlassCapsule>
            </div>
          </div>

          {/* 右侧液态玻璃悬浮操作列 */}
          <div className="absolute right-3 bottom-6 z-30 flex flex-col items-center gap-3">
            {current.actor ? (
              <button
                type="button"
                title={current.actor}
                onClick={() => current.actor_id && navigate(`/actors/${current.actor_id}`)}
                className="w-11 h-11 rounded-full overflow-hidden border-2 border-[var(--accent-2)] shadow-lg cursor-pointer bg-[#221A2B] flex items-center justify-center text-xs font-bold text-white"
              >
                {current.actor_img && !actorImgFailed[current.meta_id] ? (
                  <img
                    src={transport.resolveMediaUrl(current.actor_img)}
                    alt={current.actor}
                    onError={() => setActorImgFailed((prev) => ({ ...prev, [current.meta_id]: true }))}
                    className="w-full h-full object-cover object-top"
                  />
                ) : (
                  <span>{current.actor.slice(0, 1)}</span>
                )}
              </button>
            ) : null}

            <GlassIconButton
              round
              active={liked}
              title="点赞升温"
              onClick={() => toggleLike(current)}
              className="!w-11 !h-11"
            >
              <Heart className={`w-5 h-5 ${liked ? 'fill-[var(--accent)] text-[var(--accent)]' : ''}`} />
            </GlassIconButton>

            <GlassIconButton
              round
              title={paused ? '继续 (Space)' : '暂停 (Space)'}
              onClick={() => {
                const v = videoRef.current;
                if (!v) return;
                if (v.paused) {
                  void v.play().catch(() => {});
                  setPaused(false);
                } else {
                  v.pause();
                  setPaused(true);
                }
              }}
              className="!w-11 !h-11"
            >
              {paused ? <Play className="w-4 h-4" /> : <Pause className="w-4 h-4" />}
            </GlassIconButton>

            <GlassIconButton
              round
              title={muted ? '开启声音 (M)' : '静音 (M)'}
              onClick={() => setMuted((v) => !v)}
              className="!w-11 !h-11"
            >
              {muted ? <VolumeX className="w-5 h-5" /> : <Volume2 className="w-5 h-5" />}
            </GlassIconButton>

            <div className="flex flex-col gap-1.5 pt-1">
              <GlassIconButton
                round
                title="上一条 (↑)"
                disabled={index === 0}
                onClick={goPrev}
              >
                <ChevronUp className="w-4 h-4" />
              </GlassIconButton>
              <GlassIconButton
                round
                title="下一条 (↓)"
                onClick={() => goNext(false)}
              >
                <ChevronDown className="w-4 h-4" />
              </GlassIconButton>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
};
